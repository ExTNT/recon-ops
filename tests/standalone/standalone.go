// Package standalone runs SQL in one real PostgreSQL 16 stand-alone backend
// on CI hosts without listening sockets. It translates PostgreSQL's debug
// receiver text to pgx simple-query frames in memory, only for integration
// tests. It cannot qualify concurrent sessions, protocol binding, login
// permissions, background workers or crash recovery. For row counts use
// RETURNING: the debug receiver omits command tags for commands without rows.
package standalone

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgproto3"
	"github.com/jackc/pgx/v5/pgxpool"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

var allowed = regexp.MustCompile(`^/tmp/recon-pg\.[[:alnum:]]{8}/data$`)
var sqlError = regexp.MustCompile(`(?m)^ERROR:  ([0-9A-Z]{5}): ([^\n]+)`)
var separator = []byte("\t----\n")
var col = regexp.MustCompile(`(?ms)\t *([0-9]+): (.*?)\t\(typeid = ([0-9]+), len = (-?[0-9]+), typmod = (-?[0-9]+), byval = [tf]\)\n`)
var invalid = errors.New("unexpected standalone receiver output")

func Open(ctx context.Context, dataDir string) (*pgxpool.Pool, error) {
	real, err := filepath.EvalSymlinks(dataDir)
	// The opt-in all-differences benchmark keeps data and WAL off tmpfs.
	// Restrict it to a fresh isolated directory below this checkout.
	bench := false
	if os.Getenv("RECON_BENCH") == "isolated-all" {
		wd, e := os.Getwd()
		prefix := filepath.Join(wd, "../../.local") + "/"
		bench = e == nil && strings.HasSuffix(wd, "/tests/bench") && strings.HasPrefix(real, prefix) && allowed.MatchString("/tmp/"+strings.TrimPrefix(real, prefix))
	}
	if err != nil || real != dataDir || (!allowed.MatchString(real) && !bench) {
		return nil, errors.New("isolated /tmp/recon-pg.XXXXXXXX/data required")
	}
	version, err := os.ReadFile(filepath.Join(real, "PG_VERSION"))
	if err != nil || strings.TrimSpace(string(version)) != "16" {
		return nil, errors.New("PG16 required")
	}
	cfg, err := pgxpool.ParseConfig("host=/unused dbname=postgres user=recon_owner sslmode=disable")
	if err != nil {
		return nil, err
	}
	cfg.MaxConns = 1
	cfg.MinConns = 0
	cfg.ConnConfig.DefaultQueryExecMode = pgx.QueryExecModeSimpleProtocol
	cfg.ConnConfig.DialFunc = func(context.Context, string, string) (net.Conn, error) {
		return launch(ctx, dataDir)
	}
	p, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, err
	}
	if err = p.Ping(ctx); err != nil {
		p.Close()
		return nil, err
	}
	return p, nil
}

type client struct {
	net.Conn
	done chan struct{}
}

func (c client) Close() error {
	e := c.Conn.Close()
	select {
	case <-c.done:
	case <-time.After(10 * time.Second):
		return errors.New("standalone exit timeout")
	}
	return e
}

// Both pipes are local process streams. net.Pipe is a pair of Go channels
// for pgx's protocol reader/writer. No OS socket or network listener exists.
func launch(ctx context.Context, path string) (net.Conn, error) {
	cmd := exec.CommandContext(ctx, "postgres", "--single", "-j", "-D", path,
		"-c", "logging_collector=off", "-c", "timezone=UTC", "-c", "log_min_messages=error",
		"-c", "log_min_error_statement=panic", "-c", "log_error_verbosity=verbose", "-c", "log_line_prefix=",
		"-c", "statement_timeout=30000", "-c", "client_encoding=UTF8", "-c", "standard_conforming_strings=on", "postgres")
	in, e := cmd.StdinPipe()
	if e != nil {
		return nil, e
	}
	out, e := cmd.StdoutPipe()
	if e != nil {
		in.Close()
		return nil, e
	}
	cmd.Stderr = cmd.Stdout
	if e = cmd.Start(); e != nil {
		in.Close()
		out.Close()
		return nil, e
	}
	input := bufio.NewReaderSize(out, 128<<10)
	shutdown := func() { in.Close(); _, _ = io.Copy(io.Discard, input); _ = cmd.Wait() }
	start, e := readResult(input)
	if e != nil || !bytes.Contains(start, []byte("PostgreSQL stand-alone backend 16.")) {
		shutdown()
		return nil, fmt.Errorf("standalone PostgreSQL startup failed: %s", start)
	}
	a, b := net.Pipe()
	done := make(chan struct{})
	go func() {
		defer close(done)
		defer shutdown()
		defer b.Close()
		if err := serve(pgproto3.NewBackend(b, b), in, input); err != nil && !errors.Is(err, io.EOF) && !errors.Is(err, io.ErrClosedPipe) {
			fmt.Fprintln(os.Stderr, "standalone adapter:", err)
		}
	}()
	return client{a, done}, nil
}

func readResult(r *bufio.Reader) ([]byte, error) {
	var data []byte
	for {
		chunk, e := r.ReadSlice('>')
		data = append(data, chunk...)
		if len(data) > 64<<20 {
			return nil, errors.New("standalone result too large")
		}
		if e == bufio.ErrBufferFull {
			continue
		}
		if e != nil {
			return data, e
		}
		if bytes.Equal(data, []byte("backend>")) || bytes.HasSuffix(data, []byte("\nbackend>")) {
			c, err := r.ReadByte()
			if err != nil || c != ' ' {
				return nil, invalid
			}
			return data[:len(data)-len("backend>")], nil
		}
	}
}

func serve(b *pgproto3.Backend, in io.Writer, out *bufio.Reader) error {
	if _, err := b.ReceiveStartupMessage(); err != nil {
		return err
	}
	b.Send(&pgproto3.AuthenticationOk{})
	b.Send(&pgproto3.ParameterStatus{Name: "client_encoding", Value: "UTF8"})
	b.Send(&pgproto3.ParameterStatus{Name: "standard_conforming_strings", Value: "on"})
	state := byte('I')
	for {
		b.Send(&pgproto3.ReadyForQuery{TxStatus: state})
		if err := b.Flush(); err != nil {
			return err
		}
		req, err := b.Receive()
		if err != nil {
			return err
		}
		if _, ok := req.(*pgproto3.Terminate); ok {
			return nil
		}
		q, ok := req.(*pgproto3.Query)
		if !ok {
			return errors.New("only simple protocol supported")
		}
		sql := strings.TrimSpace(q.String)
		if sql == "" {
			b.Send(&pgproto3.EmptyQueryResponse{})
			continue
		}
		if strings.Contains(sql, ";\n\n") {
			return errors.New("standalone query contains an embedded terminator")
		}
		if !strings.HasSuffix(sql, ";") {
			sql += ";"
		}
		if _, e := io.WriteString(in, sql+"\n\n"); e != nil {
			return e
		}
		response, e := readResult(out)
		if e != nil {
			return e
		}
		if m := sqlError.FindSubmatch(response); m != nil {
			b.Send(&pgproto3.ErrorResponse{Severity: "ERROR", Code: string(m[1]), Message: string(m[2])})
			if state == 'T' {
				state = 'E'
			}
			continue
		}
		rows, e := translate(b, response)
		if e != nil {
			return e
		}
		command := strings.ToUpper(strings.TrimSuffix(strings.Fields(sql)[0], ";"))
		switch command {
		case "BEGIN", "START":
			state = 'T'
		case "COMMIT", "ROLLBACK":
			if state == 'E' {
				command = "ROLLBACK"
			}
			state = 'I'
		case "INSERT", "UPDATE", "DELETE", "SELECT", "WITH":
			if rows >= 0 {
				command = fmt.Sprintf("%s %d", command, rows)
			}
		}
		b.Send(&pgproto3.CommandComplete{CommandTag: []byte(command)})
	}
}

func translate(b *pgproto3.Backend, data []byte) (int, error) {
	if len(data) == 0 {
		return -1, nil
	}
	sets := bytes.Split(data, separator)
	if len(sets) < 2 || len(sets[len(sets)-1]) != 0 {
		return 0, invalid
	}
	var fields []pgproto3.FieldDescription
	for i, row := range sets[:len(sets)-1] {
		values := make([][]byte, len(fields))
		last := 0
		for _, m := range col.FindAllSubmatchIndex(row, -1) {
			if m[0] != last {
				return 0, invalid
			}
			last = m[1]
			field := func(j int) []byte { return row[m[2*j]:m[2*j+1]] }
			num := func(j int) int { x, _ := strconv.Atoi(string(field(j))); return x }
			pos := num(1) - 1
			name := field(2)
			if i == 0 {
				if pos != len(fields) {
					return 0, invalid
				}
				fields = append(fields, pgproto3.FieldDescription{Name: name, DataTypeOID: uint32(num(3)), DataTypeSize: int16(num(4)), TypeModifier: int32(num(5))})
				continue
			}
			if pos < 0 || pos >= len(fields) {
				return 0, invalid
			}
			prefix := string(fields[pos].Name) + " = \""
			if !bytes.HasPrefix(name, []byte(prefix)) || len(name) <= len(prefix) || name[len(name)-1] != '"' {
				return 0, invalid
			}
			values[pos] = name[len(prefix) : len(name)-1]
		}
		if len(row) != last || len(fields) == 0 {
			return 0, invalid
		}
		if i == 0 {
			b.Send(&pgproto3.RowDescription{Fields: fields})
		} else {
			b.Send(&pgproto3.DataRow{Values: values})
		}
	}
	return len(sets) - 2, nil
}

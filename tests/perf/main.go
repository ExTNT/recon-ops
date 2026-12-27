// Command perf builds deterministic integration inputs. The optional timed
// loop measures only the CPU, filesystem and algorithmic part of P26.
package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"syscall"
	"time"

	"recon/internal/reconcile"
)

type config struct {
	input, scope, day, mode string
	rows                    int64
	parts, version, runs    int
	chunk                   int64
}

func (c config) expected() int64 {
	switch c.mode {
	case "match":
		return 0
	case "all":
		return c.rows
	default:
		return c.rows / 100
	}
}
func (c config) valid() bool {
	d, e := time.Parse(time.DateOnly, c.day)
	return e == nil && d.Year() > 0 && c.input != "" && regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`).MatchString(c.scope) && c.rows > 0 && c.rows <= reconcile.MaxRecords && c.parts > 0 && c.parts <= reconcile.MaxParts && int64(c.parts) <= c.rows && c.version >= 1 && c.version <= 2147483647 && c.runs >= 0 && (c.mode == "match" || c.mode == "mixed" || c.mode == "skew" || c.mode == "all")
}
func main() {
	c := config{}
	flag.StringVar(&c.input, "input", "", "new output directory")
	flag.StringVar(&c.scope, "scope", "PERF01", "test scope")
	flag.StringVar(&c.day, "business-date", "2026-12-18", "ISO date")
	flag.StringVar(&c.mode, "mode", "mixed", "match, all, mixed or skew")
	flag.Int64Var(&c.rows, "rows", 1000000, "trades per side")
	flag.IntVar(&c.parts, "parts", 4, "parts per side")
	flag.IntVar(&c.version, "version", 1, "source revision")
	flag.IntVar(&c.runs, "runs", 0, "optional pure engine repetitions")
	flag.Int64Var(&c.chunk, "chunk-bytes", 16<<20, "sort chunk bytes")
	flag.Parse()
	if !c.valid() || flag.NArg() != 0 {
		flag.Usage()
		os.Exit(2)
	}
	if e := generate(c); e != nil {
		fmt.Fprintln(os.Stderr, e)
		os.Exit(1)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	for i := 1; i <= c.runs; i++ {
		if e := measure(ctx, c, i); e != nil {
			fmt.Fprintln(os.Stderr, e)
			os.Exit(1)
		}
	}
}
func generate(c config) error {
	if !c.valid() {
		return errors.New("invalid generator configuration")
	}
	if e := os.Mkdir(c.input, 0700); e != nil {
		return e
	}
	for _, side := range []string{"A", "B"} {
		d := filepath.Join(c.input, side)
		if e := os.Mkdir(d, 0700); e != nil {
			return e
		}
		m := reconcile.Manifest{SchemaVersion: reconcile.SchemaVersion, ScopeID: c.scope, BusinessDate: c.day, Source: side, SourceVersion: c.version, CorrectsVersion: c.version - 1, FileType: "trades", GeneratedAt: c.day + "T17:00:00+08:00", PartCount: c.parts}
		var total int64
		for part := 1; part <= c.parts; part++ {
			p, sum, e := writePart(c, d, side, part)
			if e != nil {
				return e
			}
			m.Parts = append(m.Parts, p)
			total += sum
		}
		m.Totals = []reconcile.Total{{Currency: "CNY", AmountMinor: strconv.FormatInt(total, 10), Records: c.rows}}
		b, e := json.MarshalIndent(m, "", "  ")
		if e != nil {
			return e
		}
		path := filepath.Join(d, "manifest.json")
		if e = os.WriteFile(path+".part", b, 0600); e != nil {
			return e
		}
		if e = os.Rename(path+".part", path); e != nil {
			return e
		}
	}
	return nil
}
func writePart(c config, d, side string, num int) (reconcile.Part, int64, error) {
	p := reconcile.Part{PartNo: num, Name: fmt.Sprintf("trades-%03d.csv", num)}
	path := filepath.Join(d, p.Name)
	f, e := os.OpenFile(path+".part", os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if e != nil {
		return p, 0, e
	}
	defer f.Close()
	hash := sha256.New()
	w := bufio.NewWriterSize(io.MultiWriter(f, hash), 256<<10)
	fmt.Fprintln(w, reconcile.Header)
	var sum int64
	start, stop := c.rows*int64(num-1)/int64(c.parts), c.rows*int64(num)/int64(c.parts)
	for pos := start; pos < stop; pos++ {
		key := pos + 1
		if side == "B" {
			key = c.rows - pos
		}
		price := 10000 + key%1000
		if side == "B" && (c.mode == "all" || c.mode != "match" && key%100 == 0) {
			price++
		}
		security := key % 10000
		if c.mode == "skew" && key%1000 != 0 {
			security = 1
		}
		fmt.Fprintf(w, "%s,%s,XTEST,T%09d,01,%06d,BUY,100,%d,CNY,FILLED\n", c.scope, c.day, key, security, price)
		sum += price
	}
	if e = w.Flush(); e != nil {
		return p, 0, e
	}
	if e = f.Sync(); e != nil {
		return p, 0, e
	}
	stat, e := f.Stat()
	if e != nil {
		return p, 0, e
	}
	if e = f.Close(); e != nil {
		return p, 0, e
	}
	p.SHA256 = hex.EncodeToString(hash.Sum(nil))
	p.Bytes = stat.Size()
	p.Records = stop - start
	return p, sum, os.Rename(path+".part", path)
}

func measure(ctx context.Context, c config, i int) error {
	var peak, diffs int64
	opts := reconcile.Options{WorkDir: c.input, ChunkBytes: c.chunk, Peak: func(n int64) { peak = n }}
	req := reconcile.Request{ScopeID: c.scope, BusinessDate: c.day, DirA: c.input + "/A", DirB: c.input + "/B"}
	start := time.Now()
	s, e := reconcile.Run(ctx, req, opts, reconcile.Sink{Difference: func(reconcile.Difference) error { diffs++; return nil }})
	elapsed := time.Since(start)
	if e != nil {
		return e
	}
	if !s.Conserved || s.CountA != c.rows || s.CountB != c.rows || s.Matched != c.rows-c.expected() || s.Different != c.expected() || diffs != s.Different || s.OnlyA != 0 || s.OnlyB != 0 {
		return fmt.Errorf("reference failed: %+v", s)
	}
	var usage syscall.Rusage
	if e = syscall.Getrusage(syscall.RUSAGE_SELF, &usage); e != nil {
		return e
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"run": i, "mode": c.mode, "scope": c.scope, "started": start.UTC(), "parts": c.parts, "elapsed_ms": elapsed.Milliseconds(), "rows_per_s": int64(float64(2*c.rows) / elapsed.Seconds()), "process_peak_rss_kib": usage.Maxrss, "temp_peak_bytes": peak, "os_blocks_in": usage.Inblock, "os_blocks_out": usage.Oublock, "go": runtime.Version(), "chunk_bytes": opts.ChunkBytes, "summary": s})
}

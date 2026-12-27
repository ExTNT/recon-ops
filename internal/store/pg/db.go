package pg

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
	"log/slog"
	"recon/db"
	"recon/internal/config"
	"time"
)

type DB struct {
	*pgxpool.Pool
	C config.Runtime
}
type Object = map[string]any

func JSON(v any) string {
	b, e := json.Marshal(v)
	if e != nil {
		panic(e)
	}
	return string(b)
}
func Hash(v string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(v))) }
func Token() string        { b := make([]byte, 32); rand.Read(b); return hex.EncodeToString(b) }

type Problem struct {
	Status int
	Code   string
}

func (e Problem) Error() string { return e.Code }

var (
	Conflict  = Problem{409, "STALE_VERSION"}
	Forbidden = Problem{403, "FORBIDDEN"}
	Frozen    = Problem{409, "FROZEN"}
	Invalid   = Problem{422, "INVALID_DATA"}
	Missing   = Problem{404, "NOT_FOUND"}
)

func Open(ctx context.Context, c config.Runtime) (*DB, error) {
	cfg, e := pgxpool.ParseConfig(c.DSN)
	if e != nil {
		return nil, errors.New("invalid RECON_DSN")
	}
	cfg.MaxConns = c.Pool
	cfg.ConnConfig.ConnectTimeout = 5 * time.Second
	for k, v := range map[string]string{"timezone": "UTC", "statement_timeout": "30000", "idle_in_transaction_session_timeout": "15000", "lock_timeout": "5000"} {
		cfg.ConnConfig.RuntimeParams[k] = v
	}
	p, e := pgxpool.NewWithConfig(ctx, cfg)
	if e != nil {
		return nil, e
	}
	return &DB{p, c}, nil
}
func (d *DB) Tx(ctx context.Context, fn func(pgx.Tx) error) error {
	for n := 0; ; n++ {
		e := pgx.BeginFunc(ctx, d.Pool, fn)
		var p *pgconn.PgError
		if n >= 2 || !errors.As(e, &p) || (p.Code != "40001" && p.Code != "40P01") {
			return e
		}
		slog.Warn("transaction_retry", "count", n+1, "code", p.Code)
		time.Sleep(time.Duration(25<<n) * time.Millisecond)
	}
}
func (d *DB) Migrate(ctx context.Context, init bool) error {
	// Historical backfills may legitimately outlive the 30s service
	// deadline. The migration Job has a 30-minute active deadline.
	ctx, cancel := context.WithTimeout(ctx, 25*time.Minute)
	defer cancel()
	return d.Tx(ctx, func(t pgx.Tx) error {
		// Keep lock_timeout. Never change timeouts outside this transaction.
		if _, e := t.Exec(ctx, "SET LOCAL statement_timeout = '20min'"); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, "SELECT pg_advisory_xact_lock(61990852)"); e != nil {
			return e
		}
		var known, empty bool
		var major int
		if e := t.QueryRow(ctx, `SELECT to_regclass('public.schema_migration') is not null,not exists(select 1 from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname !~ '^pg_' and n.nspname<>'information_schema'),current_setting('server_version_num')::int/10000`).Scan(&known, &empty, &major); e != nil {
			return e
		}
		if major != 16 {
			return errors.New("require PostgreSQL 16")
		}
		if !known {
			if !empty || !init {
				return errors.New("unknown database or initialization disabled")
			}
			if _, e := t.Exec(ctx, `CREATE TABLE schema_migration(version int PRIMARY KEY,checksum text NOT NULL,installed_at timestamptz DEFAULT now())`); e != nil {
				return e
			}
		} else {
			var id string
			if e := t.QueryRow(ctx, "select instance_id from system_gate").Scan(&id); e != nil {
				return e
			}
			if id != d.C.Instance {
				return errors.New("foreign instance")
			}
		}
		files, _ := db.SQL.ReadDir("migrations")
		var maxver, count int
		if e := t.QueryRow(ctx, "select coalesce(max(version),0),count(*) from schema_migration").Scan(&maxver, &count); e != nil {
			return e
		}
		if count != maxver || maxver > len(files) {
			return errors.New("incompatible migration history")
		}
		for i, file := range files {
			data, e := db.SQL.ReadFile("migrations/" + file.Name())
			if e != nil {
				return e
			}
			digest := Hash(string(data))
			if i < maxver {
				var saved string
				if e = t.QueryRow(ctx, "select checksum from schema_migration where version=$1", i+1).Scan(&saved); e != nil {
					return e
				}
				if saved != digest {
					return errors.New("checksum drift")
				}
				continue
			}
			if _, e = t.Exec(ctx, string(data)); e != nil {
				return fmt.Errorf("%s: %w", file.Name(), e)
			}
			if _, e = t.Exec(ctx, "insert into schema_migration(version,checksum) values($1,$2)", i+1, digest); e != nil {
				return e
			}
		}
		if !known {
			_, e := t.Exec(ctx, "insert into system_gate(instance_id,boot_id) values($1,$2)", d.C.Instance, d.C.Boot)
			return e
		}
		return nil
	})
}
func schemaHashes() string {
	files, _ := db.SQL.ReadDir("migrations")
	result := ""
	for _, file := range files {
		b, e := db.SQL.ReadFile("migrations/" + file.Name())
		if e != nil {
			panic(e)
		}
		result += Hash(string(b))
	}
	return result
}

var checksums = schemaHashes()

func (d *DB) Ready(ctx context.Context) error {
	files, _ := db.SQL.ReadDir("migrations")
	var ok bool
	e := d.QueryRow(ctx, `select instance_id=$1 and (select max(version) from schema_migration)=$2 and (select count(*) from schema_migration)=$2 and (select string_agg(checksum,'' order by version) from schema_migration)=$3 from system_gate`, d.C.Instance, len(files), checksums).Scan(&ok)
	if e != nil {
		return e
	}
	if !ok {
		return errors.New("incompatible instance")
	}
	return nil
}
func (d *DB) Gate(ctx context.Context, t pgx.Tx) error {
	var ok bool
	if e := t.QueryRow(ctx, "select not frozen and boot_id=$1 and instance_id=$2 from system_gate for share", d.C.Boot, d.C.Instance).Scan(&ok); e != nil {
		return e
	}
	if !ok {
		return Frozen
	}
	return nil
}

type Day struct {
	Scope, Date      string
	Revision         int
	Current, Version int64
	Frozen           bool
}

func Lock(ctx context.Context, t pgx.Tx, s, date string) (Day, error) {
	x := Day{Scope: s, Date: date}
	e := t.QueryRow(ctx, `select target_revision,coalesce(current_report_id,0),version,frozen from day_control where scope_id=$1 and business_date=$2::text::date for update`, s, date).Scan(&x.Revision, &x.Current, &x.Version, &x.Frozen)
	return x, e
}
func Audit(ctx context.Context, t pgx.Tx, s, u, req, action string, detail Object) error {
	_, e := t.Exec(ctx, `insert into audit_event(scope_id,actor,request_id,action,detail) values(nullif($1,''),$2,$3,$4,$5::jsonb)`, s, u, req, action, JSON(detail))
	return e
}
func Alert(ctx context.Context, t pgx.Tx, s, date, code, key string, freeze bool) error {
	if freeze {
		if _, e := t.Exec(ctx, `update day_control set frozen=true,reason=$3,version=version+1 where scope_id=$1 and business_date=$2::text::date and not frozen`, s, date, code); e != nil {
			return e
		}
	}
	_, e := t.Exec(ctx, `insert into alert(scope_id,business_date,code,object_key) values($1,$2::text::date,$3,$4) on conflict(scope_id,business_date,code,object_key) where closed_at is null do update set last_seen=clock_timestamp()`, s, date, code, key)
	return e
}
func One(ctx context.Context, t pgx.Tx, q string, args ...any) error {
	var one int
	e := t.QueryRow(ctx, q+" returning 1", args...).Scan(&one)
	if errors.Is(e, pgx.ErrNoRows) {
		return Conflict
	}
	return e
}
func Get(ctx context.Context, t pgx.Tx, q string, args ...any) (Object, error) {
	var obj Object
	e := t.QueryRow(ctx, "select to_jsonb(x) from ("+q+") x", args...).Scan(&obj)
	return obj, e
}

// Active serializes eligibility with a configuration change. Keep read-only
// history, identity administration and alert handling available during freezes.
func (d *DB) Active(ctx context.Context, t pgx.Tx, s string) error {
	if e := d.Gate(ctx, t); e != nil {
		return e
	}
	var enabled bool
	if e := t.QueryRow(ctx, "select enabled from scope where id=$1 for share", s).Scan(&enabled); e != nil {
		return e
	}
	if !enabled {
		return Frozen
	}
	return nil
}

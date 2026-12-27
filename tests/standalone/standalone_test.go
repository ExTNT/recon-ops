package standalone_test

import (
	"errors"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"os"
	"recon/tests/standalone"
	"testing"
	"time"
)

func TestSingle(t *testing.T) {
	d := os.Getenv("RECON_STANDALONE_DATA")
	if d == "" {
		t.Skip("isolated PostgreSQL 16 cluster needed")
	}
	ctx := t.Context()
	p, e := standalone.Open(ctx, d)
	if e != nil {
		t.Fatal(e)
	}
	defer p.Close()
	tx, e := p.Begin(ctx)
	if e != nil {
		t.Fatal(e)
	}
	_, e = tx.Exec(ctx, "create temporary table test_data(id bigint primary key,value text)")
	if e != nil {
		t.Fatal(e)
	}
	tag, e := tx.Exec(ctx, "insert into test_data values($1,$2),($3,$4) returning id", 42, "测试 \n\"x\" ' = y", 43, nil)
	if e != nil || tag.RowsAffected() != 2 {
		t.Fatal(e, tag)
	}
	rows, e := tx.Query(ctx, "select id,value,true,clock_timestamp(),to_jsonb(t) from test_data t order by id")
	if e != nil {
		t.Fatal(e)
	}
	var n int64
	for rows.Next() {
		var id int64
		var s *string
		var ok bool
		var ts time.Time
		var obj map[string]any
		if e = rows.Scan(&id, &s, &ok, &ts, &obj); e != nil {
			t.Fatal(e)
		}
		if id != 42+n || !ok || ts.IsZero() || obj["id"] != float64(id) {
			t.Fatal(id, ok, ts, obj)
		}
		if id == 42 && (s == nil || *s != "测试 \n\"x\" ' = y") {
			t.Fatal("wrong text")
		}
		if id == 43 && s != nil {
			t.Fatal("expected null")
		}
		n++
	}
	if e = rows.Err(); e != nil || n != 2 {
		t.Fatal(e, n)
	}
	var x int
	if err := tx.QueryRow(ctx, "select id from test_data where false").Scan(&x); !errors.Is(err, pgx.ErrNoRows) {
		t.Fatal(err)
	}
	_, e = tx.Exec(ctx, "insert into test_data(id) values($1)", 42)
	var pg *pgconn.PgError
	if !errors.As(e, &pg) || pg.Code != "23505" {
		t.Fatal(e)
	}
	if e = tx.Rollback(ctx); e != nil {
		t.Fatal(e)
	}
	var missing bool
	if e = p.QueryRow(ctx, "select to_regclass('test_data') is null").Scan(&missing); e != nil || !missing {
		t.Fatal(missing, e)
	}
}
func TestRefuseUnknown(t *testing.T) {
	if p, e := standalone.Open(t.Context(), t.TempDir()); e == nil {
		p.Close()
		t.Fatal("accepted foreign database")
	}
}

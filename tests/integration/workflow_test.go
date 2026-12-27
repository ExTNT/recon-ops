package integration

import (
	"context"
	"errors"
	"github.com/jackc/pgx/v5"
	"os"
	"path/filepath"
	"recon/internal/app"
	"recon/internal/config"
	"recon/internal/report"
	"recon/internal/schedule"
	"recon/internal/store/pg"
	"recon/tests/standalone"
	"strings"
	"sync"
	"testing"
	"time"
)

const scope = "TEST01"
const day = "2026-12-18"

func must(t *testing.T, e error) {
	t.Helper()
	if e != nil {
		t.Fatal(e)
	}
}
func fixture(t *testing.T) (*pg.DB, context.Context) {
	t.Helper()
	ctx := t.Context()
	dir := os.Getenv("RECON_TEST_DATA")
	sock := os.Getenv("RECON_TEST_SOCKET")
	if dir == "" && sock == "" {
		t.Skip("make test-standalone or make test-db")
	}
	c := config.Runtime{Instance: "test-local", Root: t.TempDir(), Pool: 24, Version: "integration", Boot: "test-boot", Chunk: 1 << 20, Disk: 64 << 20}
	for _, v := range []string{"archive", "inbox", "uploads", "work", "reports"} {
		p := c.Root + "/" + v
		must(t, os.Mkdir(p, 0700))
		must(t, os.WriteFile(p+"/.recon-instance", []byte(c.Instance), 0444))
	}
	var d *pg.DB
	if dir != "" {
		p, e := standalone.Open(ctx, dir)
		must(t, e)
		d = &pg.DB{Pool: p, C: c}
		_, e = p.Exec(ctx, "create role recon_app;create role recon_read;create role recon_backup;")
		must(t, e)
	} else {
		if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock || strings.ContainsAny(sock, " '") {
			t.Fatal("unknown test socket")
		}
		c.DSN = "host=" + sock + " user=recon_owner dbname=postgres sslmode=disable"
		var e error
		d, e = pg.Open(ctx, c)
		must(t, e)
	}
	t.Cleanup(func() {
		d.Close()
		filepath.WalkDir(c.Root+"/reports", func(p string, f os.DirEntry, e error) error {
			if e == nil && f.IsDir() {
				return os.Chmod(p, 0700)
			}
			return e
		})
	})
	if d.Migrate(ctx, false) == nil {
		t.Fatal("initialized without --init")
	}
	must(t, d.Migrate(ctx, true))
	must(t, d.Migrate(ctx, false))
	must(t, d.Ready(ctx))
	other := &pg.DB{Pool: d.Pool, C: c}
	other.C.Instance = "foreign"
	if other.Migrate(ctx, true) == nil {
		t.Fatal("instance identity")
	}
	return d, ctx
}
func place(t *testing.T, d *pg.DB, side string) {
	p := d.C.Root + "/inbox/" + scope + "/" + day + "/" + side + "/1"
	must(t, os.MkdirAll(p, 0700))
	for _, f := range []string{"trades-001.csv", "manifest.json"} {
		b, e := os.ReadFile("../fixtures/offset/" + side + "/" + f)
		must(t, e)
		must(t, os.WriteFile(p+"/"+f, b, 0600))
	}
}
func count(t *testing.T, d *pg.DB, q string, want int) {
	t.Helper()
	var n int
	must(t, d.QueryRow(t.Context(), "select count(*) from "+q).Scan(&n))
	if n != want {
		t.Fatalf("%s: %d != %d", q, n, want)
	}
}
func TestWorkflow(t *testing.T) {
	d, ctx := fixture(t)
	now := time.Date(2026, 12, 19, 0, 0, 0, 0, time.UTC)
	cfg := config.Rule{Timezone: "Asia/Shanghai", Start: day, Arrival: "18:00", Deadline: "23:30", Owner: "operator", Mapping: "trade-csv/v1", Calendar: map[string]string{day: "OPEN", "2026-12-19": "CLOSED"}}
	_, e := d.Exec(ctx, `insert into scope(id,mode,enabled) values ('TEST01','TEST',true); insert into source values ('TEST01','A'),('TEST01','B');update system_gate set frozen=false`)
	must(t, e)
	_, e = d.Exec(ctx, `insert into config_version(scope_id,config,actor,version,reason,state) values('TEST01',$1::jsonb,'operator',1,'integration','APPROVED')`, pg.JSON(cfg))
	must(t, e)
	_, e = d.Exec(ctx, `insert into rule_version(id,scope_id,config) select id,scope_id,config from config_version;update scope set rule_id=1`)
	must(t, e)
	place(t, d, "A")
	must(t, schedule.Scan(ctx, d, scope, now))
	count(t, d, "expected_delivery", 2)
	count(t, d, "alert where code='MISSING'", 1)
	count(t, d, "alert where code='MISSING_CALENDAR'", 1)
	place(t, d, "B")
	must(t, schedule.Scan(ctx, d, scope, now))
	must(t, schedule.Scan(ctx, d, scope, now))
	count(t, d, "alert where closed_at is null and code='MISSING'", 0)
	count(t, d, "batch", 1)
	count(t, d, "input_manifest", 2)
	var first schedule.Lease
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		var wg sync.WaitGroup
		ch := make(chan schedule.Lease, 20)
		for i := 0; i < 20; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				l, e := schedule.Claim(ctx, d)
				if e == nil {
					ch <- l
				} else if !errors.Is(e, pgx.ErrNoRows) {
					t.Error(e)
				}
			}()
		}
		wg.Wait()
		close(ch)
		if len(ch) != 1 {
			t.Fatal("claimants", len(ch))
		}
		first = <-ch
	} else {
		first, e = schedule.Claim(ctx, d)
		must(t, e)
		if _, e = schedule.Claim(ctx, d); !errors.Is(e, pgx.ErrNoRows) {
			t.Fatal(e)
		}
	}
	must(t, first.Renew(ctx, d))
	_, e = d.Exec(ctx, "update attempt set lease_until=now()-interval '1 second'")
	must(t, e)
	if !errors.Is(first.Renew(ctx, d), schedule.Lost) {
		t.Fatal("renewed after expiry")
	}
	next, e := schedule.Claim(ctx, d)
	must(t, e)
	if first.Token >= next.Token || !errors.Is(first.Renew(ctx, d), schedule.Lost) {
		t.Fatal("fence")
	}
	count(t, d, "attempt where state='LEASE_LOST'", 1)
	if !errors.Is(app.Seal(ctx, d, first, "obsolete", report.Result{}), schedule.Lost) {
		t.Fatal("stale worker submitted")
	}
	must(t, app.Execute(ctx, d, next))
	count(t, d, "candidate", 1)
	count(t, d, "stage_diff", 2)
	count(t, d, "case_work", 0)
}

// Package bench runs an opt-in single-backend measurement. There is no
// access to installed servers or active delivery endpoints.
package bench_test

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"recon/internal/app"
	"recon/internal/config"
	"recon/internal/reconcile"
	"recon/internal/report"
	"recon/internal/schedule"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"recon/tests/standalone"
)

const (
	scope = "PERF01"
	day   = "2026-12-18"
	rows  = 1500000
	parts = 6
)

func must(t *testing.T, e error) {
	t.Helper()
	if e != nil {
		t.Fatal(e)
	}
}

func TestMixedCandidate(t *testing.T) {
	if os.Getenv("RECON_BENCH") != "isolated-mixed" && os.Getenv("RECON_BENCH") != "isolated-all" {
		t.Skip("opt in with RECON_BENCH=isolated-mixed")
	}
	if os.Geteuid() == 0 {
		t.Fatal("PostgreSQL requires non-root")
	}
	for _, key := range []string{"PGDATA", "PGHOST", "PGPORT", "PGSERVICE", "PGDATABASE", "PGOPTIONS", "PGUSER", "PGPASSWORD", "RECON_DSN"} {
		t.Setenv(key, "")
		must(t, os.Unsetenv(key))
	}
	work, err := filepath.Abs("../../.local")
	must(t, err)
	must(t, os.MkdirAll(work, 0700))
	real, e := filepath.EvalSymlinks(work)
	must(t, e)
	if real != work {
		t.Fatal("unsafe scratch parent")
	}
	for _, p := range []string{work, "/tmp"} {
		if space, ok := storage.Space(p); !ok || space < 2<<30 {
			t.Fatal("need free temporary storage")
		}
	}
	if os.Getenv("RECON_BENCH") == "isolated-all" {
		if free, ok := storage.Space(work); !ok || free < 12<<30 {
			t.Fatal("all differences require 12GiB free")
		}
	}
	dir, e := os.MkdirTemp(work, "candidate-load-")
	must(t, e)
	defer os.RemoveAll(dir)
	generator := filepath.Join(dir, "recon-load")
	if out, e := exec.CommandContext(t.Context(), "go", "build", "-buildvcs=false", "-trimpath", "-o", generator, "../perf").CombinedOutput(); e != nil {
		t.Fatal(e, string(out))
	}
	for n := 1; n <= 3; n++ {
		if !t.Run(fmt.Sprintf("round%d", n), func(t *testing.T) { round(t, n, dir, generator) }) {
			return
		}
	}
}
func round(t *testing.T, n int, private, generator string) {
	ctx := t.Context()
	parent, mode, expected, output := "/tmp", "mixed", int64(rows/100), "measurements.ndjson"
	if os.Getenv("RECON_BENCH") == "isolated-all" {
		parent, mode, expected, output = filepath.Dir(private), "all", rows, "full-stage.ndjson"
	}
	data := parent + "/recon-pg." + pg.Token()[:8]
	must(t, os.Mkdir(data, 0700))
	defer os.RemoveAll(data)
	if out, e := exec.CommandContext(ctx, "initdb", "--no-locale", "-E", "UTF8", "-A", "trust", "-U", "recon_owner", "-D", data+"/data").CombinedOutput(); e != nil {
		t.Fatal(e, string(out))
	}
	p, e := standalone.Open(ctx, data+"/data")
	must(t, e)
	defer p.Close()
	root, e := os.MkdirTemp(private, "round-")
	must(t, e)
	defer func() {
		filepath.WalkDir(root+"/reports", func(path string, d os.DirEntry, e error) error {
			if e == nil && d.IsDir() {
				return os.Chmod(path, 0700)
			}
			return e
		})
		must(t, os.RemoveAll(root))
	}()
	cfg := config.Runtime{Instance: "bench-" + pg.Token()[:10], Root: root, Pool: 1, Boot: "test-boot", Version: "bench-segment-" + mode, Chunk: 16 << 20, Disk: 8 << 30}
	for _, area := range []string{"inbox", "uploads", "archive", "reports", "work"} {
		path := filepath.Join(root, area)
		must(t, os.Mkdir(path, 0700))
		must(t, os.WriteFile(path+"/.recon-instance", []byte(cfg.Instance), 0440))
	}
	d := &pg.DB{Pool: p, C: cfg}
	execute := func(q string, args ...any) { t.Helper(); _, e := d.Exec(ctx, q, args...); must(t, e) }
	execute("create role recon_app; create role recon_read; create role recon_backup;")
	must(t, d.Migrate(ctx, true))
	must(t, d.Ready(ctx))
	simulated := time.Date(2026, 12, 18, 9, 0, 0, 0, time.UTC)
	rule := config.Rule{Timezone: "Asia/Shanghai", Start: day, Arrival: "18:00", Deadline: "23:59", Owner: "operator", Mapping: reconcile.SchemaVersion, Calendar: map[string]string{day: "OPEN"}}
	for i := 1; i <= 7; i++ {
		rule.Calendar[simulated.AddDate(0, 0, i).Format(time.DateOnly)] = "CLOSED"
	}
	must(t, rule.Validate())
	execute("insert into scope(id,mode,enabled) values($1,'TEST',true)", scope)
	execute("insert into source values($1,'A'),($1,'B')", scope)
	execute("insert into config_version(scope_id,config,actor,version,reason,state) values($1,$2::jsonb,'operator',1,'synthetic load','APPROVED')", scope, pg.JSON(rule))
	execute(`insert into rule_version(id,scope_id,config) select id,scope_id,config from config_version;
 update scope set rule_id=1;update system_gate set frozen=false`)
	args := []string{"-input", root + "/generated", "-scope", scope, "-business-date", day, "-rows", strconv.Itoa(rows), "-parts", strconv.Itoa(parts), "-mode", mode}
	if out, e := exec.CommandContext(ctx, generator, args...).CombinedOutput(); e != nil {
		t.Fatal(e, string(out))
	}
	dest := root + "/inbox/" + scope + "/" + day
	for _, source := range []string{"A", "B"} {
		must(t, os.MkdirAll(dest+"/"+source, 0700))
	}
	must(t, os.Rename(root+"/generated/A", dest+"/A/1"))
	must(t, storage.Sync(dest+"/A"))
	var lsn, version string
	var pid int
	must(t, d.QueryRow(ctx, "select pg_current_wal_insert_lsn()::text,pg_backend_pid(),current_setting('server_version')").Scan(&lsn, &pid, &version))
	execute("SET ROLE recon_app")
	metrics := &sampler{}
	stop := metrics.start(ctx, pid, root+"/work")
	defer stop()
	start := time.Now()
	must(t, os.Rename(root+"/generated/B", dest+"/B/1"))
	must(t, storage.Sync(dest+"/B"))
	must(t, schedule.Scan(ctx, d, scope, simulated))
	queued := time.Now()
	must(t, app.Work(ctx, d))
	done := time.Now()
	var s reconcile.Summary
	var attempt int64
	var state, artifact, digest string
	must(t, d.QueryRow(ctx, `select c.summary,c.attempt_id,b.state,c.artifact,c.digest
 from candidate c join batch b on b.id=c.batch_id where b.scope_id=$1 and b.business_date=$2::text::date`, scope, day).Scan(&s, &attempt, &state, &artifact, &digest))
	found := time.Now()
	stop()
	execute("RESET ROLE")
	var wal int64
	must(t, d.QueryRow(ctx, "select pg_wal_lsn_diff(pg_current_wal_insert_lsn(),$1::text::pg_lsn)::bigint", lsn).Scan(&wal))
	var staged, correct, candidates, files, normal int
	must(t, d.QueryRow(ctx, `select count(*),count(*) filter(where kind='D' and reasons=array['AMOUNT_MINOR']::text[] and (b->>'amount_minor')::numeric-(a->>'amount_minor')::numeric=1),
  (select count(*) from candidate),(select count(*) from input_file),(select count(*) from control_total where attempt_id=$1 and unit='CNY' and delta=$2::bigint)
  from stage_diff where attempt_id=$1`, attempt, -expected).Scan(&staged, &correct, &candidates, &files, &normal))
	must(t, report.Verify(ctx, root+"/reports/"+artifact, digest))
	if state != "REVIEW_PENDING" || s.Result != "DIFF" || !s.Conserved || s.CountA != rows || s.CountB != rows || s.Matched != rows-expected || s.Different != expected || s.OnlyA+s.OnlyB != 0 || s.TotalAMinor != "15749250000" || s.TotalBMinor != strconv.FormatInt(15749250000+expected, 10) || int64(staged) != expected || correct != staged || files != parts*2 || candidates != 1 || normal != 1 || wal <= 0 || metrics.pgMax == 0 || metrics.goMax == 0 || metrics.workMax == 0 {
		t.Fatalf("unexpected result summary=%+v stage=%d correct=%d files=%d candidates=%d controls=%d wal=%d metrics=%+v", s, staged, correct, files, candidates, normal, wal, metrics)
	}
	var usage syscall.Rusage
	must(t, syscall.Getrusage(syscall.RUSAGE_SELF, &usage))
	m := map[string]any{"run": n, "started_at": start.UTC(), "go": runtime.Version(), "postgres": version, "environment": "postgres-standalone", "mode": mode, "build": cfg.Version, "parts_per_source": parts, "summary": s, "stage_count": staged, "candidate_state": state, "artifact_sha256": digest, "wal_bytes": wal,
		"scan_ms": queued.Sub(start).Milliseconds(), "worker_ms": done.Sub(queued).Milliseconds(), "query_ms": found.Sub(done).Milliseconds(), "end_to_end_ms": found.Sub(start).Milliseconds(), "go_peak_rss_kib_sample": metrics.goMax, "postgres_peak_rss_kib_sample": metrics.pgMax, "work_peak_bytes_sample": metrics.workMax, "process_peak_rss_kib": usage.Maxrss, "samples": metrics.samples, "interval_ms": 25, "chunk_bytes": cfg.Chunk}
	if mode == "all" {
		var dbBytes int64
		must(t, d.QueryRow(ctx, "select pg_database_size(current_database())").Scan(&dbBytes))
		m["database_bytes"] = dbBytes
		execute("analyze stage_diff;analyze case_occurrence;analyze recon_case;analyze candidate")
		execute(`create temp table measured_plan(plan jsonb);
 do $$declare result json; begin
 execute $page$explain (analyze, buffers, format json) select key,kind,a,b,reasons from stage_diff where attempt_id=1 and key>'' order by key limit 51$page$ into result;
 insert into measured_plan values(result::jsonb); end$$;`)
		var plan map[string]any
		must(t, d.QueryRow(ctx, "select plan->0 from measured_plan").Scan(&plan))
		m["candidate_page_plan"] = plan
	}
	b, e := json.Marshal(m)
	must(t, e)
	t.Log(string(b))
	// Append-only test evidence. Never overwrite evidence from an earlier run.
	out, e := os.OpenFile(output, os.O_CREATE|os.O_WRONLY|os.O_APPEND|syscall.O_NOFOLLOW, 0644)
	must(t, e)
	_, e = out.Write(append(b, '\n'))
	must(t, e)
	must(t, out.Sync())
	must(t, out.Close())
}

type sampler struct {
	goMax, pgMax, workMax int64
	samples               int
}

func rss(pid int) int64 {
	b, e := os.ReadFile(fmt.Sprintf("/proc/%d/status", pid))
	if e != nil {
		return 0
	}
	for _, line := range strings.Split(string(b), "\n") {
		if strings.HasPrefix(line, "VmRSS:") {
			v, _ := strconv.ParseInt(strings.Fields(line)[1], 10, 64)
			return v
		}
	}
	return 0
}
func (s *sampler) start(parent context.Context, pid int, dir string) func() {
	ctx, cancel := context.WithCancel(parent)
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		tick := time.NewTicker(25 * time.Millisecond)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				s.goMax = max(s.goMax, rss(os.Getpid()))
				s.pgMax = max(s.pgMax, rss(pid))
				var bytes int64
				filepath.WalkDir(dir, func(path string, entry os.DirEntry, err error) error {
					if err == nil && entry.Type().IsRegular() && entry.Name() != ".recon-instance" {
						if info, e := entry.Info(); e == nil {
							bytes += info.Size()
						}
					}
					return nil
				})
				s.workMax = max(s.workMax, bytes)
				s.samples++
			}
		}
	}()
	return func() { cancel(); wg.Wait() }
}

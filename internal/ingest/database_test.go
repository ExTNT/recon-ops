package ingest

import (
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"recon/internal/config"
	"recon/internal/reconcile"
	"recon/internal/store/pg"
	"recon/tests/standalone"
)

func require(t *testing.T, e error) {
	t.Helper()
	if e != nil {
		t.Fatal(e)
	}
}
func isolated(t *testing.T) *pg.DB {
	t.Helper()
	if os.Geteuid() == 0 {
		t.Skip("PostgreSQL requires non-root")
	}
	if out, e := exec.Command("postgres", "--version").Output(); e != nil || !bytes.Contains(out, []byte(" 16.")) {
		t.Skip("PostgreSQL 16 not on PATH")
	}
	ctx := t.Context()
	base := "/tmp/recon-pg." + pg.Token()[:8]
	require(t, os.Mkdir(base, 0700))
	t.Cleanup(func() { os.RemoveAll(base) })
	dir := base + "/data"
	if out, e := exec.CommandContext(ctx, "initdb", "--no-locale", "-E", "UTF8", "-A", "trust", "-U", "recon_owner", "-D", dir).CombinedOutput(); e != nil {
		t.Fatal(e, string(out))
	}
	p, e := standalone.Open(ctx, dir)
	require(t, e)
	t.Cleanup(p.Close)
	c := config.Runtime{Root: t.TempDir(), Instance: "test-ingest", Boot: "boot-ingest"}
	for _, v := range []string{"inbox", "archive", "uploads"} {
		require(t, os.Mkdir(c.Root+"/"+v, 0700))
		require(t, os.WriteFile(c.Root+"/"+v+"/.recon-instance", []byte(c.Instance), 0440))
	}
	d := &pg.DB{Pool: p, C: c}
	_, e = d.Exec(ctx, "create role recon_app;create role recon_read;create role recon_backup;")
	require(t, e)
	require(t, d.Migrate(ctx, true))
	_, e = d.Exec(ctx, `insert into scope(id,mode,enabled) values('TEST01','TEST',true);
 insert into source values('TEST01','A'),('TEST01','B');
 insert into config_version(scope_id,config,actor,version,reason,state) values('TEST01','{}','ops',1,'test','APPROVED');
 insert into rule_version(id,scope_id,config) select id,scope_id,config from config_version;
 update system_gate set frozen=false;
 insert into day_control(scope_id,business_date) values('TEST01','2026-12-18');
 insert into expected_delivery(scope_id,business_date,source,rule_id,arrival,deadline)
 select scope_id,'2026-12-18',source,1,now()-interval '1 hour',now()+interval '1 hour' from source;
 set role recon_app;`)
	require(t, e)
	return d
}

func TestIngestDatabase(t *testing.T) {
	ctx := t.Context()
	d := isolated(t)
	scan := func() { t.Helper(); require(t, Scan(ctx, d, "TEST01")) }
	count := func(q string, n int) int {
		t.Helper()
		var got int
		require(t, d.QueryRow(ctx, "select count(*) from "+q).Scan(&got))
		if got != n {
			t.Errorf("%s got %d want %d", q, got, n)
		}
		return got
	}
	place := func(side string, version int, channel string) (string, Identity) {
		t.Helper()
		src := "../../tests/fixtures/offset/" + side
		m, e := reconcile.ReadManifest(src)
		require(t, e)
		m.SourceVersion = version
		m.CorrectsVersion = version - 1
		a := Identity{m.ScopeID, m.BusinessDate, side, version}
		dir, e := a.Dir(d.C.Root + "/" + channel)
		require(t, e)
		require(t, os.MkdirAll(dir, 0700))
		csv, e := os.ReadFile(src + "/trades-001.csv")
		require(t, e)
		b, e := json.Marshal(m)
		require(t, e)
		for name, data := range map[string][]byte{"manifest.json": b, "trades-001.csv": csv} {
			require(t, os.WriteFile(dir+"/"+name, data, 0600))
			if channel == "uploads" {
				_, e = d.Exec(ctx, "insert into upload(scope_id,business_date,source,source_version,name,actor,digest) values('TEST01','2026-12-18',$1,$2,$3,'uploader',$4)", side, version, name, pg.Hash(string(data)))
				require(t, e)
			}
		}
		return dir, a
	}
	dir, a := place("A", 1, "inbox")
	require(t, os.Rename(dir+"/manifest.json", dir+"/manifest.json.part"))
	scan()
	count("pending_input where channel='inbox' and state='WAITING_MANIFEST'", 1)
	require(t, os.Rename(dir+"/manifest.json.part", dir+"/manifest.json"))
	// A crash leaves a durable archive before the first database registration.
	key, e := Archive(d.C.Root+"/archive", dir, a)
	require(t, e)
	require(t, os.RemoveAll(dir))
	scan()
	scan()
	count("input_manifest where actor='recovery' and state='VALIDATED'", 1)
	count("pending_input", 0)
	previous := d.C.Root + "/archive/" + key + "/trades-001.csv"
	before, e := reconcile.Digest(previous)
	require(t, e)
	// Missing predecessor, lexical trap 10 before 2, and mixed ingress paths.
	place("A", 10, "inbox")
	scan()
	count("alert where code='MISSING_PREDECESSOR' and closed_at is null", 1)
	count("pending_input where state='WAITING_PREDECESSOR' and source_version=10 and channel='inbox' and observed_parts=part_count", 1)
	for n := 9; n >= 2; n-- {
		channel := "inbox"
		if n%2 == 0 {
			channel = "uploads"
		}
		place("A", n, channel)
	}
	scan()
	scan()
	count("input_manifest where state='VALIDATED'", 10)
	count("ingest_cursor", 9)
	count("input_manifest where actor='uploader'", 4)
	count("alert where code='MISSING_PREDECESSOR' and closed_at is null", 0)
	count("pending_input", 0)
	// A missing part is not acknowledged. Reappearance must be discovered even
	// when the manifest itself has not been touched.
	b, _ := place("B", 1, "inbox")
	require(t, os.Rename(b+"/trades-001.csv", b+"/trades-001.csv.part"))
	scan()
	incomplete := count("input_manifest where source='B'", 0)
	alerts := count("alert where code='MISSING_PART' and closed_at is null", 1)
	count("pending_input where state='WAITING_PARTS' and missing_parts=array[1] and observed_parts=0", 1)
	require(t, os.Rename(b+"/trades-001.csv.part", b+"/trades-001.csv"))
	scan()
	count("input_manifest where source='B' and state='VALIDATED'", 1)
	count("alert where code='MISSING_PART' and closed_at is null", 0)
	count("pending_input", 0)
	var stamp string
	require(t, d.QueryRow(ctx, "select updated_at::text from ingest_cursor where source='B'").Scan(&stamp))
	scan()
	var unchanged bool
	require(t, d.QueryRow(ctx, "select updated_at::text=$1 from ingest_cursor where source='B'", stamp).Scan(&unchanged))
	if !unchanged {
		t.Fatal("reprocessed unchanged source")
	}
	// A same-size rewrite with restored mtime cannot evade the cursor.
	path := b + "/trades-001.csv"
	stat, e := os.Stat(path)
	require(t, e)
	data, e := os.ReadFile(path)
	require(t, e)
	changed := strings.Replace(string(data), "11000", "11001", 1)
	require(t, os.WriteFile(path, []byte(changed), 0600))
	require(t, os.Chtimes(path, stat.ModTime(), stat.ModTime()))
	scan()
	scan()
	conflicts := count("input_manifest where source='B' and state='QUARANTINED' and error_code='VERSION_CONFLICT'", 1)
	count("day_control where frozen and reason='VERSION_CONFLICT'", 1)
	count("alert where code='VERSION_CONFLICT'", 1)
	count("input_manifest where source='B' and state='VALIDATED'", 1)
	after, e := reconcile.Digest(previous)
	require(t, e)
	if before != after {
		t.Fatal("old archive overwritten")
	}
	for _, v := range []int{11, 12} {
		dir, _ := place("A", v, "inbox")
		if v == 11 {
			hash, e := os.ReadFile(dir + "/manifest.json")
			require(t, e)
			require(t, os.WriteFile(dir+"/manifest.json", bytes.Replace(hash, []byte("trade-csv/v1"), []byte("trade-csv/v3"), 1), 0600))
		} else {
			csv, e := os.ReadFile(dir + "/trades-001.csv")
			require(t, e)
			require(t, os.WriteFile(dir+"/trades-001.csv", bytes.Replace(csv, []byte("10000"), []byte("11000"), 1), 0600))
		}
		scan()
		count("input_manifest where source='A' and state='QUARANTINED' and source_version="+strconv.Itoa(v), 1)
	}
	invalid := count("input_manifest where error_code='INVALID_MANIFEST'", 1)
	digests := count("input_manifest where error_code='BAD_DIGEST'", 1)
	require(t, os.RemoveAll(filepath.Dir(previous)))
	scan()
	count("alert where code='ARCHIVE_MISSING'", 1)
	t.Logf("OBSERVED A03 %s", pg.JSON(pg.Object{"incomplete_received": incomplete, "missing_part_alerts": alerts,
		"version_conflicts": conflicts, "invalid_manifests": invalid, "bad_digests": digests, "archive_sha256": after}))
	t.Log("EVIDENCE A03")
}

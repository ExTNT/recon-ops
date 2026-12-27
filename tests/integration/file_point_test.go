package integration

import (
	"bytes"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"recon/internal/app"
	"recon/internal/ingest"
	"recon/internal/schedule"
)

// Verify the byte inventory with the actual WAL marker and postgres-backed
// ingestion, before a scheduled scan can archive a newly accepted upload.
func TestFilePoint(t *testing.T) {
	ctx := t.Context()
	d, api, now, _, approve := calendarFixture(t, "recon_points_test")
	approve("OPEN")
	for _, side := range []string{"A", "B"} {
		place(t, d, side)
	}
	must(t, schedule.Scan(ctx, d, scope, now))
	must(t, app.Work(ctx, d))
	correction(t, d, "A", 2, nil)
	// Bytes differ from the declared SHA. Verification must use the actual
	// archived bytes, not require an invalid declaration to be true.
	damaged := filepath.Join(d.C.Root, "inbox", scope, day, "A", "2", "trades-001.csv")
	raw, e := os.ReadFile(damaged)
	must(t, e)
	must(t, os.WriteFile(damaged, bytes.ReplaceAll(raw, []byte("10000"), []byte("11000")), 0600))
	third := filepath.Join(d.C.Root, "inbox", scope, day, "A", "3")
	must(t, os.MkdirAll(third, 0700))
	must(t, os.WriteFile(filepath.Join(third, "manifest.json"), []byte{0xff, 0x00, 0xfe}, 0600))
	must(t, ingest.Scan(ctx, d, scope))
	var codes string
	must(t, d.QueryRow(ctx, "select string_agg(error_code,',' order by id) from input_manifest").Scan(&codes))
	t.Log("quarantine classifications", codes)
	count(t, d, "input_manifest where state='QUARANTINED' and error_code in ('BAD_DIGEST','INVALID_MANIFEST')", 2)
	endpoint := "uploads?scope_id=" + scope + "&business_date=" + day + "&source=B&source_version=2&name=trades-001.csv"
	// The previous attempt linked the bytes but stopped before committing.
	orphan := filepath.Join(d.C.Root, "uploads", scope, day, "B", "2", "trades-001.csv")
	must(t, os.MkdirAll(filepath.Dir(orphan), 0750))
	must(t, os.WriteFile(orphan, raw, 0600))
	api.call("SOURCE_B", endpoint, raw, "", 200)
	api.call("SOURCE_B", endpoint, []byte("distinct conflict evidence"), "", 409)
	count(t, d, "upload", 1)
	count(t, d, "day_control where frozen", 1)
	// The public test database is disposable; no installed connection can
	// enter calendarFixture. Compare the marker with a read-only inventory.
	psql := func(file string) []byte {
		t.Helper()
		cmd := exec.CommandContext(ctx, "psql", "-XAtq", "-h", os.Getenv("RECON_TEST_SOCKET"), "-U", "recon_owner", "-d", "recon_points_test", "-v", "ON_ERROR_STOP=1", "-v", "point=recon_20261218T000000Z")
		sql, err := os.ReadFile("../../deploy/backup/references.sql")
		must(t, err)
		cmd.Args = append(cmd.Args, "-v", "file_references="+strings.TrimSpace(string(sql)))
		cmd.Args = append(cmd.Args, "-f", "../../deploy/backup/"+file)
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("point query: %v %s", err, out)
		}
		return out
	}
	marker := psql("point.sql")
	pos := bytes.LastIndex(marker, []byte("point|"))
	if pos < 1 {
		t.Fatal("missing marker")
	}
	refs := marker[:pos]
	markerEpoch, e := strconv.ParseInt(strings.Split(string(marker[pos:]), "|")[1], 10, 64)
	must(t, e)
	testPointDashboard(t, api, markerEpoch)
	for kind, n := range map[string]int{"archive": 2, "quarantine": 2, "reports": 1, "uploads": 2} {
		if actual := bytes.Count(refs, []byte(kind+"|")); actual != n {
			t.Fatalf("missing %s references, want %d got %d", kind, n, actual)
		}
	}
	if !bytes.Equal(psql("references.sql"), refs) {
		t.Fatal("read only inventory differs from WAL point")
	}

	// Deliver a third body strictly after the point and leave an unrelated
	// receive-in-progress file. Neither belongs to the recovery snapshot.
	release := t.TempDir()
	markerFile := filepath.Join(release, "refs")
	must(t, os.WriteFile(markerFile, marker, 0600))
	uploadDir := filepath.Join(d.C.Root, "uploads")
	must(t, os.WriteFile(filepath.Join(uploadDir, ".upload-in-progress"), []byte("not yet durable"), 0600))
	late := strings.Replace(endpoint, "source_version=2", "source_version=3", 1)
	api.call("SOURCE_B", late, raw, "", 200)
	list, err := exec.CommandContext(ctx, "python3", "-B", "../../ops/point.py", "upload-list", markerFile).Output()
	must(t, err)
	if bytes.Count(list, []byte("\n")) != 3 {
		t.Fatal("wrong selective backup inventory")
	}
	copyFiles := exec.CommandContext(ctx, "rsync", "-a", "--no-links", "--no-devices", "--no-specials", "--files-from=-",
		uploadDir+"/", filepath.Join(release, "uploads")+"/")
	copyFiles.Stdin = bytes.NewReader(list)
	if out, e := copyFiles.CombinedOutput(); e != nil {
		t.Fatalf("copy uploads: %v %s", e, out)
	}
	copied := 0
	must(t, filepath.WalkDir(filepath.Join(release, "uploads"), func(path string, f os.DirEntry, err error) error {
		if err == nil && f.Type().IsRegular() {
			copied++
		}
		return err
	}))
	if copied != 3 {
		t.Fatal("expected marker, committed upload and one conflict only", copied)
	}
	var uploads bytes.Buffer
	for _, row := range strings.Split(string(refs), "\n") {
		if strings.HasPrefix(row, "uploads|") {
			uploads.WriteString(row + "\n")
		}
	}
	check := exec.CommandContext(ctx, "python3", "-B", "../../ops/point.py", "refs", release)
	check.Stdin = &uploads
	if out, e := check.CombinedOutput(); e != nil {
		t.Fatalf("copied reference verification: %v %s", e, out)
	}
	t.Log("rsync included committed portal bytes, excluded interrupted and post-marker uploads")
	verify := func(want bool) {
		t.Helper()
		cmd := exec.CommandContext(ctx, "python3", "-B", "../../ops/point.py", "refs", d.C.Root)
		cmd.Stdin = bytes.NewReader(refs)
		out, err := cmd.CombinedOutput()
		if (err == nil) != want {
			t.Fatalf("expected verification %t, got %v %s", want, err, out)
		}
	}
	verify(true)
	for _, row := range strings.Split(strings.TrimSpace(string(refs)), "\n") {
		kind, key, _ := strings.Cut(row, "|")
		key, _, _ = strings.Cut(key, "|")
		var path string
		switch kind {
		case "uploads":
			path = filepath.Join(d.C.Root, kind, key)
		case "quarantine":
			name := "manifest.json"
			if strings.Contains(key, "/A/2/") {
				name = "trades-001.csv"
			}
			path = filepath.Join(d.C.Root, "archive", key, name)
		default:
			continue
		}
		original, err := os.ReadFile(path)
		must(t, err)
		must(t, os.Rename(path, path+".missing"))
		verify(false)
		must(t, os.Rename(path+".missing", path))
		must(t, os.Chmod(path, 0600))
		altered := bytes.Clone(original)
		altered[0] ^= 1
		must(t, os.WriteFile(path, altered, 0600))
		verify(false)
		must(t, os.WriteFile(path, original, 0600))
		verify(true)
	}
	t.Log("7 WAL-aligned references: 2 accepted, 2 quarantined, 1 candidate, 1 pending upload and 1 conflict. Missing or altered bytes blocked.")
}

// Use a real database connection to exercise the same registration query as the
// backup service. Never infer a current point from the insertion timestamp.
func testPointDashboard(t *testing.T, api client, markerEpoch int64) {
	t.Helper()
	snapshot := func() M { return api.call("OPS", "dashboard", nil, "", 200) }
	missing := func() {
		t.Helper()
		summary := snapshot()
		for _, key := range []string{"backup_at", "backup_point_at", "backup_age_seconds"} {
			if value, ok := summary[key]; !ok || value != nil {
				t.Fatalf("missing point leaked %s=%v", key, value)
			}
		}
	}
	missing()
	run := func(args ...string) ([]byte, error) {
		base := []string{"-XAtq", "-h", os.Getenv("RECON_TEST_SOCKET"), "-U", "recon_owner", "-d", "recon_points_test", "-v", "ON_ERROR_STOP=1"}
		return exec.CommandContext(t.Context(), "psql", append(base, args...)...).CombinedOutput()
	}
	if out, err := run("-c", `insert into recovery_point(point_key) values ('recon_20261202T000000Z');
        insert into recovery_point(point_key,instance_id,release_version,marker_at) values
        ('recon_20261203T000000Z','old-instance','1.0.0-point-test',now()),
        ('recon_20261204T000000Z','calendar-test','1.0.0-previous',now())`); err != nil {
		t.Fatalf("prior version: %v %s", err, out)
	}
	missing()
	register := func(key string, epoch int64, instance string) ([]byte, error) {
		t.Helper()
		return run("-v", "point="+key, "-v", "instance="+instance, "-v", "release=1.0.0-point-test",
			"-v", "epoch="+strconv.FormatInt(epoch, 10), "-f", "../../deploy/backup/register.sql")
	}
	if out, err := register("recon_20261205T000000Z", markerEpoch, "wrong-host"); err == nil && len(out) > 0 {
		t.Fatal("registered a foreign point")
	}
	if _, err := register("recon_20261205T000000Z", markerEpoch+86400, "calendar-test"); err == nil {
		t.Fatal("registered a future restore point")
	}
	if _, err := run("-c", "insert into recovery_point(point_key,marker_at) values('recon_20261205T000000Z',now())"); err == nil {
		t.Fatal("registered a marker without source fields")
	}
	missing()
	key := "recon_20261206T000000Z"
	// An old point can have just been copied to the backup medium.
	if out, err := register(key, markerEpoch-1800, "calendar-test"); err != nil || strings.TrimSpace(string(out)) != key {
		t.Fatalf("register old point: %v %s", err, out)
	}
	if out, err := register(key, markerEpoch, "calendar-test"); err == nil {
		t.Fatalf("reused checkpoint identity: %s", out)
	}
	old := snapshot()
	if old["backup_age_seconds"].(float64) < 1798 || old["backup_at"] == old["backup_point_at"] {
		t.Fatal("recent registration must not hide old WAL marker")
	}
	if out, err := register("recon_20261218T000000Z", markerEpoch, "calendar-test"); err != nil {
		t.Fatalf("register marker: %v %s", err, out)
	}
	latest := snapshot()
	stamp, err := time.Parse(time.RFC3339Nano, latest["backup_point_at"].(string))
	must(t, err)
	now, err := time.Parse(time.RFC3339Nano, latest["server_time"].(string))
	must(t, err)
	if stamp.Unix() != markerEpoch || int64(latest["backup_age_seconds"].(float64)) != now.Unix()-markerEpoch {
		t.Fatal("dashboard marker and clock differ from WAL point")
	}
	t.Log("Dashboard distinguished earlier version and instance, missing evidence, old and current WAL epochs, and rejected duplicate registration")
}

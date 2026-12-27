package integration

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"

	"recon/internal/app"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

func TestInputProgress(t *testing.T) {
	d, c, now, _, approve := calendarFixture(t, "recon_progress_test")
	ctx := t.Context()
	approve("OPEN")
	scan := func() { t.Helper(); must(t, schedule.Scan(ctx, d, scope, now)) }
	get := func(filter string) []any {
		t.Helper()
		return c.call("OPS", "pending-inputs?scope_id=TEST01"+filter, nil, "", 200)["items"].([]any)
	}
	row := func(side, channel, state string, parts int) M {
		t.Helper()
		for _, o := range get("&business_date=" + day + "&state=" + state) {
			r := o.(M)
			if r["source"] == side && r["channel"] == channel && r["state"] == state && r["source_version"] == float64(1) &&
				r["observed_parts"] == float64(parts) && r["observed_at"] != nil {
				for _, k := range []string{"name", "digest", "archive_key", "actor", "path"} {
					if _, ok := r[k]; ok {
						t.Fatal("pending data exposure", k)
					}
				}
				return r
			}
		}
		t.Fatal("missing pending input", side, channel, state, parts, get(""))
		return nil
	}
	prefix := "uploads?scope_id=TEST01&business_date=2026-12-18&source=B&source_version=1&name="
	csv, err := os.ReadFile("../fixtures/offset/B/trades-001.csv")
	must(t, err)
	manifest, err := os.ReadFile("../fixtures/offset/B/manifest.json")
	must(t, err)
	upload := func(name string, data []byte) {
		t.Helper()
		c.call("SOURCE_B", prefix+name, data, "part-"+name, 200)
	}
	upload("trades-001.csv", csv)
	upload("trades-001.csv", csv)
	one := row("B", "uploads", "WAITING_MANIFEST", 1)
	if one["part_count"] != nil || one["manifest_present"] != false || len(get("")) != 1 {
		t.Fatal(one)
	}
	c.call("OPS", "pending-inputs?scope_id=OTHER01", nil, "", 403)
	place(t, d, "A")
	dir := filepath.Join(d.C.Root, "inbox", scope, day, "A", "1")
	write := func(name string, content []byte) {
		t.Helper()
		must(t, os.WriteFile(filepath.Join(dir, name), content, 0640))
	}
	current, err := os.ReadFile(filepath.Join(dir, "manifest.json"))
	must(t, err)
	must(t, os.Rename(filepath.Join(dir, "manifest.json"), filepath.Join(dir, "manifest.json.part")))
	write("trades-002.csv.part", []byte("not ready"))
	scan()
	row("A", "inbox", "WAITING_MANIFEST", 1)
	page := c.call("OPS", "pending-inputs?scope_id=TEST01&limit=1", nil, "", 200)
	cursor := page["next_cursor"].(string)
	if cursor == "" || len(get("&limit=1&cursor="+cursor)) != 1 {
		t.Fatal("progress pagination", page)
	}
	count(t, d, "input_manifest", 0)
	upload("manifest.json", manifest)
	row("B", "uploads", "PENDING_SCAN", 1)
	var m M
	must(t, json.Unmarshal(current, &m))
	header := csv[:bytes.IndexByte(csv, '\n')+1]
	parts := m["parts"].([]any)
	for i := 2; i <= 4; i++ {
		parts = append(parts, M{"name": fmt.Sprintf("trades-%03d.csv", i), "part_no": i,
			"bytes": len(header), "records": 0, "sha256": fmt.Sprintf("%x", sha256.Sum256(header))})
	}
	m["parts"], m["part_count"] = parts, 4
	write("trades-003.csv", header)
	write("manifest.json", []byte(pg.JSON(m)))
	scan()
	scan()
	two := row("A", "inbox", "WAITING_PARTS", 2)
	for _, bad := range []string{"array[4,2]", "array[2,2]", "array[0,4]", "array[2,5]", "array[2,NULL]"} {
		if _, err = d.Exec(ctx, "update pending_input set missing_parts="+bad+" where source='A'"); err == nil {
			t.Fatal("invalid ordinal list accepted", bad)
		}
	}
	if len(get("")) != 1 || two["manifest_present"] != true || two["part_count"] != float64(4) || pg.JSON(two["missing_parts"]) != "[2,4]" {
		t.Fatal("all absent ordinals required", two)
	}
	count(t, d, "input_manifest where source='B' and state='VALIDATED'", 1)
	count(t, d, "input_manifest where source='A'", 0)
	count(t, d, "batch", 0)
	write("trades-004.csv", header)
	scan()
	three := row("A", "inbox", "WAITING_PARTS", 3)
	if three["id"] != two["id"] || pg.JSON(three["missing_parts"]) != "[2]" {
		t.Fatal(three)
	}
	write("trades-002.csv", header)
	scan()
	if len(get("")) != 0 {
		t.Fatal("stale partial deliveries", get(""))
	}
	count(t, d, "input_manifest where state='VALIDATED'", 2)
	count(t, d, "snapshot_file", 5)
	count(t, d, "alert where code='MISSING_PART' and closed_at is null", 0)
	must(t, app.Work(ctx, d))
	count(t, d, "candidate where summary->>'different'='2' and summary->>'count_a'='2'", 1)
	c.call("SOURCE_B", prefix+"trades-001.csv", csv, "different-key", 200)
	for range 2 {
		resp := c.call("SOURCE_B", prefix+"extra.csv", csv, "closed-version", 409)
		if resp["code"] != "VERSION_SEALED" {
			t.Fatal("unauthorized append confused with conflict", resp)
		}
	}
	count(t, d, "day_control where frozen", 0)
	if _, err := os.Lstat(filepath.Join(d.C.Root, "uploads", scope, day, "B", "1", "extra.csv")); !os.IsNotExist(err) {
		t.Fatal("appended to closed version")
	}
	if len(get("")) != 0 {
		t.Fatal("repeated receipt recreated a pending input")
	}
	var next M
	must(t, json.Unmarshal(manifest, &next))
	next["source_version"], next["corrects_version"] = 2, 1
	newVersion := "uploads?scope_id=TEST01&business_date=2026-12-18&source=B&source_version=2&name="
	c.call("SOURCE_B", newVersion+"manifest.json", []byte(pg.JSON(next)), "second-manifest", 200)
	scan()
	waiting := get("&state=WAITING_PARTS")
	if len(waiting) != 1 || pg.JSON(waiting[0].(M)["missing_parts"]) != "[1]" {
		t.Fatal("missing upload", waiting)
	}
	results := make(chan error, 2)
	start := make(chan struct{})
	for range 2 {
		go func() { <-start; results <- schedule.Scan(ctx, d, scope, now) }()
	}
	close(start)
	c.call("SOURCE_B", newVersion+"trades-001.csv", csv, "second-part", 200)
	for range 2 {
		must(t, <-results)
	}
	scan()
	if len(get("")) != 0 {
		t.Fatal("an obsolete scan recreated a partial input")
	}
	count(t, d, "input_manifest where source='B' and source_version=2 and state='VALIDATED'", 1)
	count(t, d, "alert where code='MISSING_PART' and closed_at is null", 0)
	count(t, d, "pending_input", 0)
	count(t, d, "batch", 2)
	// The stored receipt is still authoritative after a lost volume entry.
	// Removing a file after receipt must never permit a conflicting body
	// to acquire the registered name or return the original receipt.
	third := "uploads?scope_id=TEST01&business_date=2026-12-18&source=B&source_version=3&name=trades-001.csv"
	receipt := c.call("SOURCE_B", third, csv, "third-receipt", 200)
	stored := filepath.Join(d.C.Root, "uploads", scope, day, "B", "3", "trades-001.csv")
	preserved := filepath.Join(d.C.Root, "work", "saved-input")
	must(t, os.Rename(stored, preserved))
	c.call("SOURCE_B", third, header, "different-content", 409)
	c.call("SOURCE_B", third, header, "different-content", 409)
	if _, err = os.Lstat(stored); !os.IsNotExist(err) {
		t.Fatal("foreign body admitted as original")
	}
	if receipt["digest"] != pg.Hash(string(csv)) {
		t.Fatal("wrong original receipt")
	}
	count(t, d, "alert where code='VERSION_CONFLICT' and object_key='B3/"+pg.Hash(string(header))+"'", 1)
	count(t, d, "day_control where frozen and reason='VERSION_CONFLICT'", 1)
	count(t, d, "upload where source_version=3 and digest='"+pg.Hash(string(csv))+"'", 1)
	conflict, err := os.ReadFile(filepath.Join(d.C.Root, "uploads", "conflict-"+pg.Hash(string(header))))
	must(t, err)
	if !bytes.Equal(conflict, header) {
		t.Fatal("missing conflicting evidence")
	}
	recovered := c.call("SOURCE_B", third, csv, "restore-receipt", 200)
	if recovered["id"] != receipt["id"] {
		t.Fatal("duplicate receipt for exact restoration")
	}
	body, err := os.ReadFile(stored)
	must(t, err)
	if !bytes.Equal(body, csv) {
		t.Fatal("wrong restored file")
	}
	// A damaged physical file cannot be accepted by trusting the database
	// digest alone, even if the resubmitted body matches the receipt.
	damaged := filepath.Join(filepath.Dir(stored), ".damaged")
	must(t, os.WriteFile(damaged, header, 0440))
	must(t, os.Rename(damaged, stored))
	tampered := c.call("SOURCE_B", third, csv, "tampered-entry", 409)
	if tampered["code"] != "VERSION_CONFLICT" {
		t.Fatal("physical damage hidden", tampered)
	}
	count(t, d, "alert where code='VERSION_CONFLICT' and object_key='B3/"+pg.Hash(string(csv))+"'", 1)
	body, err = os.ReadFile(stored)
	must(t, err)
	if !bytes.Equal(body, header) {
		t.Fatal("damaged file overwritten")
	}
	count(t, d, "day_control where frozen and reason='VERSION_CONFLICT'", 1)
	must(t, os.Rename(preserved, stored))
	t.Log("Observed missing #2 and #4 across scans, ignored temporary names, recovered original totals. Upload receipt, physical observation and validation stayed distinct.")
}

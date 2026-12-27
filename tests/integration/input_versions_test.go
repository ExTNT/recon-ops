package integration

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"recon/internal/app"
	"recon/internal/ingest"
	"recon/internal/reconcile"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

func correction(t *testing.T, d *pg.DB, side string, version int, alter func(string) string) {
	t.Helper()
	root := filepath.Join("../fixtures/offset", side)
	data, e := os.ReadFile(filepath.Join(root, "trades-001.csv"))
	must(t, e)
	csv := string(data)
	if alter != nil {
		csv = alter(csv)
	}
	raw, e := os.ReadFile(filepath.Join(root, "manifest.json"))
	must(t, e)
	var manifest reconcile.Manifest
	must(t, json.Unmarshal(raw, &manifest))
	manifest.SourceVersion = version
	manifest.CorrectsVersion = version - 1
	manifest.Parts[0].Bytes = int64(len(csv))
	manifest.Parts[0].SHA256 = pg.Hash(csv)
	dest := filepath.Join(d.C.Root, "inbox", scope, day, side, strconv.Itoa(version))
	must(t, os.MkdirAll(dest, 0700))
	must(t, os.WriteFile(filepath.Join(dest, "trades-001.csv"), []byte(csv), 0600))
	must(t, os.WriteFile(filepath.Join(dest, "manifest.json"), []byte(pg.JSON(manifest)), 0600))
}

func TestInputVersions(t *testing.T) {
	ctx := t.Context()
	d, api, now, _, approve := calendarFixture(t, "recon_versions_test")
	scan := func() { t.Helper(); must(t, schedule.Scan(ctx, d, scope, now)) }
	approve("OPEN")
	place(t, d, "A")
	place(t, d, "B")
	scan()
	must(t, app.Work(ctx, d))
	proposal := func() M {
		t.Helper()
		preview := api.call("OPS", "replay-previews", M{"mode": "CORRECTION", "business_date": day}, "", 200)
		return M{"mode": "CORRECTION", "business_date": day, "preview_id": preview["id"], "snapshot_id": preview["snapshot_id"], "expected_current_report_id": 0, "reason": "recompute this input"}
	}
	pending := api.call("OPS", "replay-requests", proposal(), "", 202)
	second := proposal()
	candidate := api.call("REVIEWER", "candidates/1", nil, "", 200)
	binding := M{"reason": "decline stale input"}
	for _, k := range []string{"version", "digest", "snapshot_id", "expected_current_report_id"} {
		binding[k] = candidate[k]
	}
	// Stop between registering a correction and scanning the queue. A malformed
	// replacement must not silently turn its preceding file back into a winner.
	correction(t, d, "A", 2, func(csv string) string { return strings.Replace(csv, "10000", "-10000", 1) })
	must(t, ingest.Scan(ctx, d, scope))
	count(t, d, "input_manifest where source='A' and source_version=2 and error_code='INVALID_RECORD'", 1)
	api.call("REVIEWER", "candidates/1/approve", binding, "", 409)
	api.call("OPS", "replay-requests", second, "", 409)
	api.call("REVIEWER", fmt.Sprintf("replay-requests/%v/approve", pending["id"]), M{"version": pending["version"], "reason": "no longer current"}, "", 409)
	count(t, d, "expected_delivery where source='A' and state='QUARANTINED'", 1)
	correction(t, d, "B", 2, nil)
	scan()
	count(t, d, "report", 0)
	count(t, d, "batch", 1)
	count(t, d, "input_snapshot", 1)
	correction(t, d, "A", 3, nil)
	scan()
	count(t, d, "batch where revision=2 and state='QUEUED'", 1)
	count(t, d, "input_snapshot s join input_manifest a on a.id=s.a join input_manifest b on b.id=s.b where a.source_version=3 and b.source_version=2", 1)
	must(t, app.Work(ctx, d))
	// A cross-row duplicate is discovered by the merge worker, not at intake.
	correction(t, d, "B", 3, func(csv string) string { return strings.ReplaceAll(csv, "T002", "T001") })
	scan()
	if e := app.Work(ctx, d); reconcile.Code(e) != "DUPLICATE_KEY" {
		t.Fatalf("duplicate should fail: %v", e)
	}
	correction(t, d, "A", 4, nil)
	scan()
	count(t, d, "batch", 3)
	count(t, d, "input_snapshot", 3)
	correction(t, d, "B", 4, nil)
	scan()
	must(t, app.Work(ctx, d))
	count(t, d, "batch where revision=4 and state='REVIEW_PENDING'", 1)
	count(t, d, "input_snapshot s join input_manifest a on a.id=s.a join input_manifest b on b.id=s.b where a.source_version=4 and b.source_version=4", 1)
	count(t, d, "expected_delivery where state='VALIDATED'", 2)
	count(t, d, "report", 0)
	// An independent rule approval changes the basis of a manual correction
	// before it is authorized, even without a newer batch or input file.
	stale := proposal()
	pending = api.call("OPS", "replay-requests", proposal(), "", 202)
	approve("18:15")
	api.call("OPS", "replay-requests", stale, "", 409)
	api.call("REVIEWER", fmt.Sprintf("replay-requests/%v/approve", pending["id"]), M{"version": pending["version"], "reason": "rule changed"}, "", 409)
	count(t, d, "batch", 4)

	// A replacement can register while a previous worker is still merging.
	// Reject the duplicate, preserving the validated delivery of the next input.
	correction(t, d, "B", 5, func(csv string) string { return strings.ReplaceAll(csv, "T002", "T001") })
	scan()
	lease, err := schedule.Claim(ctx, d)
	must(t, err)
	correction(t, d, "B", 6, nil)
	must(t, ingest.Scan(ctx, d, scope))
	err = app.Execute(ctx, d, lease)
	var detail *reconcile.Error
	if !errors.As(err, &detail) || detail.Code != "DUPLICATE_KEY" {
		t.Fatalf("expected duplicate: %v", err)
	}
	must(t, lease.Fail(ctx, d, detail.Code, detail))
	count(t, d, "expected_delivery where state='VALIDATED'", 2)
	count(t, d, "input_manifest where source='B' and source_version=5 and error_code='DUPLICATE_KEY'", 1)
	scan()
	must(t, app.Work(ctx, d))
	count(t, d, "input_snapshot s join input_manifest a on a.id=s.a join input_manifest b on b.id=s.b where a.source_version=4 and b.source_version=6 and s.rule_id=2", 1)
	count(t, d, "batch where state='REVIEW_PENDING'", 1)
	count(t, d, "report", 0)
	t.Log("stale correction rule rejected, late duplicate preserved the newer validated delivery")
	t.Log("both newer malformed versions blocked; approvals and replays rejected, automatic pairing resumed only on corrected inputs")
}

package integration

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"recon/internal/app"
	"recon/internal/delivery"
	"recon/internal/reconcile"
	artifact "recon/internal/report"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

func controlFixture(t *testing.T, database string) (*pg.DB, client) {
	t.Helper()
	ctx := t.Context()
	d, c, now, _, approve := calendarFixture(t, database)
	approve("OPEN")
	for _, side := range []string{"A", "B"} {
		dir := filepath.Join(d.C.Root, "inbox", scope, day, side, "1")
		must(t, os.MkdirAll(dir, 0700))
		for _, name := range []string{"trades-001.csv", "manifest.json"} {
			b, err := os.ReadFile(filepath.Join("../fixtures/multicurrency", side, name))
			must(t, err)
			must(t, os.WriteFile(filepath.Join(dir, name), b, 0600))
		}
	}
	must(t, schedule.Scan(ctx, d, scope, now))
	must(t, app.Work(ctx, d))
	count(t, d, "control_total", 2)
	return d, c
}
func controlApproval(t *testing.T, c client) (M, M) {
	t.Helper()
	candidate := c.call("REVIEWER", "candidates/1", nil, "", 200)
	if candidate["summary"].(M)["total_a_minor"] != nil {
		t.Fatal("forbidden currency aggregation")
	}
	binding := M{"reason": "Review currency controls separately"}
	for _, key := range []string{"snapshot_id", "digest", "version", "expected_current_report_id"} {
		binding[key] = candidate[key]
	}
	return candidate, binding
}

func TestControlReviewBindings(t *testing.T) {
	for _, stage := range []string{"approve", "dispatch", "download"} {
		t.Run(stage, func(t *testing.T) {
			ctx := t.Context()
			d, c := controlFixture(t, "recon_binding_"+stage+"_test")
			_, binding := controlApproval(t, c)
			if stage != "approve" {
				c.call("REVIEWER", "candidates/1/approve", binding, "", 200)
			}
			if stage == "download" {
				must(t, delivery.Dispatch(ctx, d))
			}
			// The real directory, file bytes and digest are intact. The
			// isolated database no longer agrees with the signed-off result.
			cfg := d.C
			cfg.DSN = strings.Replace(cfg.DSN, "user=recon_app", "user=recon_owner", 1)
			owner, err := pg.Open(ctx, cfg)
			must(t, err)
			defer owner.Close()
			_, err = owner.Exec(ctx, `alter table candidate disable trigger user;
			update candidate set content_digest=repeat('0',64) where id=1;
			alter table candidate enable trigger user`)
			must(t, err)
			switch stage {
			case "approve":
				resp := c.call("REVIEWER", "candidates/1/approve", binding, "", 409)
				if resp["code"] != "ARTIFACT_INVALID" {
					t.Fatal(resp)
				}
				count(t, d, "report", 0)
				count(t, d, "outbox", 0)
			case "dispatch":
				must(t, delivery.Dispatch(ctx, d))
				count(t, d, "delivery", 0)
				count(t, d, "outbox where state='SENT'", 0)
			case "download":
				resp := c.call("RECIPIENT", "reports/1/download", nil, "", 409)
				if resp["code"] != "ARTIFACT_INVALID" {
					t.Fatal(resp)
				}
				count(t, d, "delivery_event where action='DOWNLOAD'", 0)
				count(t, d, "pending_download", 0)
			}
			count(t, d, "day_control where frozen and reason='ARTIFACT_INVALID'", 1)
			count(t, d, "alert where code='ARTIFACT_INVALID' and closed_at is null", 1)
			count(t, d, "receipt", 0)
		})
	}
}

func TestControlReviewLegacy(t *testing.T) {
	ctx := t.Context()
	d, c := controlFixture(t, "recon_control_legacy_test")
	_, binding := controlApproval(t, c)
	t.Run("pre-migration inconsistency stops a new approval", func(t *testing.T) {
		// Simulate an inconsistent, previously sealed row in this disposable
		// database. The normal application role cannot perform this operation.
		cfg := d.C
		cfg.DSN = strings.Replace(cfg.DSN, "user=recon_app", "user=recon_owner", 1)
		owner, err := pg.Open(ctx, cfg)
		must(t, err)
		defer owner.Close()
		_, err = owner.Exec(ctx, `alter table control_total disable trigger user;
			update control_total set amount_a=amount_a+1,amount_b=amount_b+1 where unit='CNY';
			alter table control_total enable trigger user`)
		must(t, err)
		rejected := c.call("REVIEWER", "candidates/1/approve", binding, "", 409)
		if rejected["code"] != "INVARIANT_FAILED" {
			t.Fatal("failed to distinguish a control mismatch from a version conflict", rejected)
		}
		count(t, d, "alert where code='INVARIANT_FAILED' and object_key='candidate/1'", 1)
		count(t, d, "report", 0)
		count(t, d, "outbox", 0)
		count(t, d, "day_control where frozen and reason='INVARIANT_FAILED'", 1)
	})
}
func TestControlReview(t *testing.T) {
	ctx := t.Context()
	d, c := controlFixture(t, "recon_controls_test")
	t.Run("declarations are immutable", func(t *testing.T) {
		for _, column := range []string{"manifest", "source_version", "actor", "archive_key", "digest"} {
			var allowed bool
			must(t, d.QueryRow(ctx, "select has_column_privilege(current_user,'input_manifest',$1,'UPDATE')", column).Scan(&allowed))
			if allowed {
				t.Errorf("application can rewrite %s", column)
			}
		}
	})
	check := func(role, path string) {
		t.Helper()
		next := ""
		for i, want := range []M{
			{"currency": "CNY", "amount_a": "375", "amount_b": "253", "delta": "122"},
			{"currency": "USD", "amount_a": "0", "amount_b": "1", "delta": "-1"},
		} {
			page := c.call(role, path+"?scope_id=TEST01&limit=1"+next, nil, "", 200)
			rows := page["items"].([]any)
			if page["timezone"] != "Asia/Shanghai" || len(rows) != 1 || pg.JSON(rows[0]) != pg.JSON(want) {
				t.Fatalf("wrong monetary controls for %s page %d: %v", role, i+1, page)
			}
			next = "&cursor=" + page["next_cursor"].(string)
			if i == 0 && next != "&cursor=CNY" || i == 1 && next != "&cursor=" {
				t.Fatal("wrong cursor", next)
			}
		}
	}
	const proposed = "candidates/1/totals"
	const published = "reports/1/totals"
	check("REVIEWER", proposed)
	c.call("REVIEWER", published, nil, "", 404)
	c.call("REVIEWER", "candidates/999/totals", nil, "", 404)
	for _, u := range []string{"ADMIN", "OPS", "RECIPIENT", "AUDITOR", "HANDLER"} {
		c.call(u, proposed, nil, "", 403)
	}
	for _, bad := range []string{"-1", "US", "eUr", "CNYX", "AA%2F"} {
		c.call("REVIEWER", proposed+"?scope_id=TEST01&cursor="+bad, nil, "", 422)
	}
	c.call("REVIEWER", proposed+"?scope_id=TEST01&state=CURRENT", nil, "", 400)
	c.call("REVIEWER", proposed+"?scope_id=TEST01&limit=101", nil, "", 422)
	empty := c.call("REVIEWER", proposed+"?scope_id=TEST01&cursor=USD", nil, "", 200)
	if pg.JSON(empty["items"]) != "[]" || empty["next_cursor"] != "" {
		t.Fatal("bad empty page", empty)
	}
	candidate, binding := controlApproval(t, c)
	c.call("REVIEWER", "candidates/1/approve", binding, "", 200)
	for _, u := range []string{"ADMIN", "OPS", "HANDLER"} {
		c.call(u, published, nil, "", 403)
	}
	check("AUDITOR", published)
	check("REVIEWER", published)
	c.call("RECIPIENT", published, nil, "", 404)
	must(t, delivery.Dispatch(ctx, d))
	check("RECIPIENT", published)
	count(t, d, "receipt", 0)
	count(t, d, "delivery_event where action='DOWNLOAD'", 0)
	// Freeze publication without destroying the reviewer's original evidence.
	report := c.call("AUDITOR", "reports", nil, "", 200)["items"].([]any)[0].(M)
	req := c.call("OPS", "reports/1/withdrawals", M{"version": report["version"], "reason": "Withdraw this test report"}, "", 200)
	c.call("REVIEWER", fmt.Sprintf("withdrawals/%.0f/approve", req["id"]), M{"version": req["version"], "reason": "withdraw authorized test"}, "", 200)
	c.call("RECIPIENT", published, nil, "", 404)
	check("AUDITOR", published)
	count(t, d, "receipt", 0)
	t.Run("sealed currency cannot be added", func(t *testing.T) {
		cancel := errors.New("rollback test")
		err := d.Tx(ctx, func(tx pgx.Tx) error {
			_, e := tx.Exec(ctx, "insert into control_total values(1,'EUR',1,1,0)")
			if e != nil {
				return e
			}
			return cancel
		})
		var pe *pgconn.PgError
		if !errors.As(err, &pe) || pe.Code != "23514" || pe.ConstraintName != "sealed_currency_set" {
			t.Fatal("post-seal currency was not rejected", err)
		}
	})
	// Check the independent handoff to PostgreSQL. A balanced pair of
	// false amounts leaves the delta unchanged and must still be rejected.
	t.Run("declared currencies bind every sealed candidate", func(t *testing.T) {
		must(t, d.Tx(ctx, func(tx pgx.Tx) error {
			x, err := pg.Lock(ctx, tx, scope, day)
			if err != nil {
				return err
			}
			_, err = schedule.Queue(ctx, tx, x, int64(candidate["snapshot_id"].(float64)), "OPS", "Independent controls", true)
			return err
		}))
		lease, err := schedule.Claim(ctx, d)
		must(t, err)
		var diffs []reconcile.Difference
		var controls []reconcile.Control
		summary, err := reconcile.Run(ctx, reconcile.Request{
			ScopeID: scope, BusinessDate: day, DirA: "../fixtures/multicurrency/A", DirB: "../fixtures/multicurrency/B",
		}, reconcile.Options{WorkDir: t.TempDir()}, reconcile.Sink{
			Difference: func(row reconcile.Difference) error {
				diffs = append(diffs, row)
				return nil
			},
			Control: func(c reconcile.Control) error {
				if c.Kind == "AMOUNT" {
					controls = append(controls, c)
				}
				return nil
			},
		})
		must(t, err)
		must(t, app.Stage(ctx, d, lease, diffs))
		for name, change := range map[string]func(*artifact.Result){
			"same delta, wrong sources": func(r *artifact.Result) {
				r.Controls[0].A, r.Controls[0].B = "376", "254"
			},
			"missing currency":       func(r *artifact.Result) { r.Controls = r.Controls[0:1] },
			"wrong difference total": func(r *artifact.Result) { r.Controls[0].DiffB = "252" },
			"extra matched pair": func(r *artifact.Result) {
				r.Summary.CountA++
				r.Summary.CountB++
				r.Summary.Matched++
			},
			"mixed currencies": func(r *artifact.Result) { r.Summary.TotalAMinor = "375" },
			"rounded fraction": func(r *artifact.Result) { r.Controls[0].A, r.Controls[0].B = "375.1", "253.1" },
		} {
			result := artifact.Result{Digest: pg.Hash("control"), ContentDigest: pg.Hash("control records"),
				Summary: summary, Controls: slices.Clone(controls)}
			change(&result)
			if err := app.Seal(ctx, d, lease, "invalid-control", result); reconcile.Code(err) != "INVARIANT_FAILED" {
				t.Fatalf("%s accepted or misclassified: %v", name, err)
			}
			count(t, d, "candidate", 1)
			count(t, d, "control_total", 2)
			count(t, d, "attempt where state='RUNNING'", 1)
		}
		must(t, lease.Fail(ctx, d, "INVARIANT_FAILED", nil))
		count(t, d, "day_control where frozen and reason='INVARIANT_FAILED'", 1)
	})
	t.Log("CNY +122 and USD -1 conserved separately. Sealed controls are scoped, paginated, non-delivering and readable after withdrawal only with review access.")
}

package metrics

import (
	"context"
	"fmt"
	"net/http"
	"recon/internal/store/pg"
	"time"
)

func Register(m *http.ServeMux, d *pg.DB) {
	m.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) { fmt.Fprintln(w, "ok") })
	m.HandleFunc("GET /version", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprintln(w, pg.JSON(pg.Object{"version": d.C.Version}))
	})
	m.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
		defer cancel()
		if d.Ready(ctx) != nil {
			http.Error(w, "dependency", 503)
			return
		}
		fmt.Fprintln(w, "ready")
	})
	m.HandleFunc("GET /metrics", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 4*time.Second)
		defer cancel()
		var age, queued, expired, receipts, alerts, risks, stale int64
		err := d.QueryRow(ctx, `select
 coalesce((select max(greatest(0,extract(epoch from now()-coalesce(scan_at,'epoch'::timestamptz)))) from scope s left join scan_cursor c on c.scope_id=s.id where s.enabled),0)::bigint,
 (select count(*) from batch where state='QUEUED'),(select count(*) from attempt where state='RUNNING' and lease_until<=clock_timestamp()),
 (select count(*) from delivery where state in ('AVAILABLE','OVERDUE') and deadline<now()),
 (select count(*) from alert where closed_at is null),
 (select count(*) from alert where code='BATCH_AT_RISK' and closed_at is null),
 (select count(*) from batch b join scope s on s.id=b.scope_id
    join day_control x on x.scope_id=b.scope_id and x.business_date=b.business_date
    left join attempt a on a.batch_id=b.id and a.fence_token=b.fence_token
    left join batch_forecast f on f.batch_id=b.id and f.batch_version=b.version and f.build=$1
      and f.observed_at between now()-interval '150 seconds' and now()
    where b.state in ('RUNNING','QUEUED') and s.enabled and not x.frozen and x.target_revision=b.revision
      and greatest(b.created_at,a.created_at,a.finished_at)<now()-interval '150 seconds'
      and f.batch_id is null and exists(select from system_gate where not frozen))`, d.C.Version).
			Scan(&age, &queued, &expired, &receipts, &alerts, &risks, &stale)
		if err != nil {
			http.Error(w, "dependency", 503)
			return
		}
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		fmt.Fprintf(w, "recon_scan_age_seconds %d\nrecon_queue_depth %d\nrecon_expired_leases %d\nrecon_overdue_receipts %d\nrecon_open_alerts %d\nrecon_deadline_risks %d\nrecon_stale_forecasts %d\n", age, queued, expired, receipts, alerts, risks, stale)
	})
}

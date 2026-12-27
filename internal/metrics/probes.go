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
		var a, b, c, e, f int64
		err := d.QueryRow(ctx, `select
 coalesce((select max(greatest(0,extract(epoch from now()-coalesce(scan_at,'epoch'::timestamptz)))) from scope s left join scan_cursor c on c.scope_id=s.id where s.enabled),0)::bigint,
 (select count(*) from batch where state='QUEUED'),(select count(*) from attempt where state='RUNNING' and lease_until<=clock_timestamp()),
 (select count(*) from delivery where state in ('AVAILABLE','OVERDUE') and deadline<now()),(select count(*) from alert where closed_at is null)`).Scan(&a, &b, &c, &e, &f)
		if err != nil {
			http.Error(w, "dependency", 503)
			return
		}
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		fmt.Fprintf(w, "recon_scan_age_seconds %d\nrecon_queue_depth %d\nrecon_expired_leases %d\nrecon_overdue_receipts %d\nrecon_open_alerts %d\n", a, b, c, e, f)
	})
}

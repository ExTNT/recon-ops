package app

import (
	"context"
	"errors"
	"github.com/jackc/pgx/v5"
	"log/slog"
	"net/http"
	"recon/internal/delivery"
	"recon/internal/httpapi"
	"recon/internal/metrics"
	"recon/internal/schedule"
	"recon/internal/store/pg"
	"time"
)

func Serve(parent context.Context, d *pg.DB, mode string) error {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	mux := http.NewServeMux()
	metrics.Register(mux, d)
	if mode == "api" {
		mux.Handle("/v1/", httpapi.New(d))
	}
	server := &http.Server{Addr: d.C.Addr, Handler: mux, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 5 * time.Minute, WriteTimeout: 15 * time.Minute, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 32 << 10}
	result := make(chan error, 1)
	go func() { result <- server.ListenAndServe(); cancel() }()
	if mode == "api" {
		<-ctx.Done()
	} else {
		var next time.Time
		for ctx.Err() == nil {
			var err error
			if mode == "worker" {
				err = Work(ctx, d)
			} else {
				if time.Now().After(next) {
					err = delivery.Overdue(ctx, d)
					if err == nil {
						if e := schedule.Forecast(ctx, d); e != nil && !errors.Is(e, pg.Frozen) && ctx.Err() == nil {
							slog.Error("batch_forecast_failed", "mode", mode, "type", "dependency_or_job")
						}
					}
					next = time.Now().Add(time.Minute)
				}
				if err == nil {
					err = delivery.Dispatch(ctx, d)
				}
			}
			if err == nil {
				continue
			}
			if !errors.Is(err, pgx.ErrNoRows) && !errors.Is(err, pg.Frozen) && ctx.Err() == nil {
				slog.Error("background_operation_failed", "mode", mode, "type", "dependency_or_job")
			}
			select {
			case <-ctx.Done():
			case <-time.After(2 * time.Second):
			}
		}
	}
	stop, finish := context.WithTimeout(context.Background(), 25*time.Second)
	defer finish()
	if e := server.Shutdown(stop); e != nil {
		return e
	}
	if e := <-result; !errors.Is(e, http.ErrServerClosed) {
		return e
	}
	return nil
}

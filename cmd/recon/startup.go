package main

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"recon/internal/store/pg"
)

// A new Pod can run before the node's network policy has granted access
// to PostgreSQL. Retry a read-only connection check, never a business command.
func awaitDatabase(ctx context.Context, db *pg.DB) error {
	wait, cancel := context.WithTimeout(ctx, 40*time.Second)
	defer cancel()
	delay := 250 * time.Millisecond
	for attempt := 1; ; attempt++ {
		err := db.Ping(wait)
		if err == nil {
			return nil
		}
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if wait.Err() != nil {
			return pg.Problem{Status: 503, Code: "DATABASE_UNAVAILABLE"}
		}
		if !retryStartup(err) {
			return err
		}
		if attempt == 1 || attempt%5 == 0 {
			slog.Warn("database_connect_pending", "attempt", attempt, "version", version)
		}
		select {
		case <-wait.Done():
			if ctx.Err() != nil {
				return ctx.Err()
			}
			return pg.Problem{Status: 503, Code: "DATABASE_UNAVAILABLE"}
		case <-time.After(delay):
		}
		delay = min(2*delay, 2*time.Second)
	}
}

func retryStartup(err error) bool {
	var server *pgconn.PgError
	if errors.As(err, &server) {
		switch server.Code {
		case "57P03", "53300", "08001", "08006":
			return true
		}
		return false
	}
	var netErr net.Error
	return errors.As(err, &netErr) || errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF)
}

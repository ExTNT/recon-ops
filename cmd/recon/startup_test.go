package main

import (
	"context"
	"errors"
	"path/filepath"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"recon/internal/config"
	"recon/internal/store/pg"
)

func TestStartupPolicy(t *testing.T) {
	for code, want := range map[string]bool{"57P03": true, "53300": true, "28P01": false, "42501": false, "3D000": false, "23505": false} {
		if retryStartup(&pgconn.PgError{Code: code}) != want {
			t.Errorf("SQLSTATE %s", code)
		}
	}
	if retryStartup(errors.New("network or password text")) {
		t.Fatal("untyped errors must not cause a retry")
	}
}

func TestStartupHonorsCancellation(t *testing.T) {
	socket := filepath.Join(t.TempDir(), "no-server")
	db, err := pg.Open(context.Background(), config.Runtime{Pool: 1, DSN: "user=test dbname=test host=" + socket + " port=5443 sslmode=disable"})
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 120*time.Millisecond)
	defer cancel()
	if err = awaitDatabase(ctx, db); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("startup wait returned %T", err)
	}
}

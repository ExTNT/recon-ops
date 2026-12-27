package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5/pgconn"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"recon/internal/config"
	"recon/internal/store/pg"
	"strings"
	"testing"
)

func TestLoginDependencyDiagnostics(t *testing.T) {
	// A real pgx pool with an absent socket. The connection error embeds
	// the database role, socket and endpoint; none may reach our logs.
	cfg := config.Runtime{DSN: "host=" + filepath.Join(t.TempDir(), "private_socket") + " user=private_role dbname=private_db sslmode=disable", Pool: 1}
	db, err := pg.Open(t.Context(), cfg)
	if err != nil {
		t.Fatal("DSN")
	}
	defer db.Close()
	var log bytes.Buffer
	old := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&log, nil)))
	defer slog.SetDefault(old)
	h := New(db)
	r := httptest.NewRequest(http.MethodPost, "/v1/sessions", strings.NewReader(`{"username":"private_actor","password":"private_password"}`))
	r.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != http.StatusServiceUnavailable || !strings.Contains(w.Body.String(), "DEPENDENCY") {
		t.Fatal("missing safe refusal", w.Code)
	}
	if strings.Contains(log.String()+w.Body.String(), "private_") {
		t.Fatal("sensitive details in failure")
	}
	var event map[string]any
	err = json.Unmarshal(log.Bytes(), &event)
	if err != nil || event["msg"] != "request_failed" || event["operation"] != "sessions" || event["failure"] != "connection" || event["pool_max"] != float64(1) || event["elapsed_ms"] == nil {
		t.Fatal("missing classified operation and pool sample")
	}
}
func TestSafeDependencyClasses(t *testing.T) {
	for _, item := range []struct {
		err  error
		want string
	}{
		{fmt.Errorf("outer: %w", context.DeadlineExceeded), "timeout"}, {context.Canceled, "cancelled"},
		{&pgconn.PgError{Code: "55P03", Message: "private"}, "lock"}, {&pgconn.PgError{Code: "57014"}, "timeout"},
		{&pgconn.PgError{Code: "08006"}, "connection"}, {&pgconn.PgError{Code: "XX000"}, "sql"},
		{&os.PathError{Op: "open", Path: "private_file", Err: os.ErrNotExist}, "storage"},
		{errors.New("private error"), "dependencies"},
	} {
		if failureClass(item.err) != item.want {
			t.Fatalf("classification should be %s", item.want)
		}
	}
}

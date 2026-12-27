package httpapi

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"os"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

// Driver errors may contain connection strings, parameters, paths or SQL.
// Only emit a fixed classification and a sample of pool occupancy.
func failureClass(err error) string {
	var db *pgconn.PgError
	var connection *pgconn.ConnectError
	var path *os.PathError
	var netErr net.Error
	switch {
	case errors.Is(err, context.Canceled):
		return "cancelled"
	case errors.Is(err, context.DeadlineExceeded), pgconn.Timeout(err), errors.As(err, &netErr) && netErr.Timeout():
		return "timeout"
	case errors.As(err, &db):
		switch {
		case db.Code == "55P03", db.Code == "40P01":
			return "lock"
		case db.Code == "57014":
			return "timeout"
		case strings.HasPrefix(db.Code, "08"), db.Code == "53300", db.Code == "57P03":
			return "connection"
		default:
			return "sql"
		}
	case errors.As(err, &connection), errors.As(err, &netErr):
		return "connection"
	case errors.As(err, &path):
		return "storage"
	default:
		return "dependencies"
	}
}

func (s *Server) observe(event, route string, started time.Time, err error) {
	// route is the operation template from contracts, never the raw URI.
	fields := []any{"operation", route, "elapsed_ms", time.Since(started).Milliseconds()}
	if s.DB != nil && s.DB.Pool != nil {
		stat := s.DB.Stat()
		fields = append(fields, "pool_max", stat.MaxConns(), "pool_in_use", stat.AcquiredConns(),
			"pool_idle", stat.IdleConns(), "pool_connecting", stat.ConstructingConns())
	}
	if err != nil {
		fields = append(fields, "failure", failureClass(err))
		slog.Error(event, fields...)
		return
	}
	slog.Warn(event, fields...)
}

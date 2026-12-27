package main

import (
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5/pgconn"
	"log/slog"
	"os"
	"os/signal"
	"recon/internal/app"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/schedule"
	"recon/internal/store/pg"
	"strconv"
	"strings"
	"syscall"
	"time"
)

var version = "dev"

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stderr, nil)))
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "recon check|version|migrate|bootstrap|enroll|rotate|gate|cleanup|api|worker|scan|dispatch")
		os.Exit(2)
	}
	if os.Args[1] == "check" {
		os.Exit(check(os.Args[2:]))
	}
	if os.Args[1] == "version" {
		fmt.Println(version)
		return
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if e := run(ctx, os.Args[1:]); e != nil && !errors.Is(e, context.Canceled) {
		code := "DEPENDENCY"
		var p pg.Problem
		var pe *pgconn.PgError
		if errors.As(e, &p) {
			code = p.Code
		}
		if errors.As(e, &pe) {
			code = pe.Code
		}
		slog.Error("command_failed", "code", code, "version", version)
		os.Exit(3)
	}
}
func run(ctx context.Context, args []string) error {
	c, e := config.Load(version)
	if e != nil {
		return e
	}
	d, e := pg.Open(ctx, c)
	if e != nil {
		return e
	}
	defer d.Close()
	if e = awaitDatabase(ctx, d); e != nil {
		return e
	}
	if args[0] == "migrate" {
		if len(args) > 2 || len(args) == 2 && args[1] != "--init" {
			return pg.Invalid
		}
		return d.Migrate(ctx, len(args) == 2)
	}
	if e = d.Ready(ctx); e != nil {
		return e
	}
	switch args[0] {
	case "cleanup":
		if len(args) == 1 {
			return app.Cleanup(ctx, d, false)
		}
		if len(args) == 4 && args[1] == "--resume" && args[2] == c.Instance {
			return app.ResumeCleanup(ctx, d, args[3])
		}
		if len(args) == 3 && args[1] == "--apply" && args[2] == c.Instance {
			return app.Cleanup(ctx, d, true)
		}
		return pg.Invalid
	case "scan":
		scope := ""
		if len(args) == 3 && args[1] == "--scope" && config.ID.MatchString(args[2]) {
			scope = args[2]
		} else if len(args) != 1 {
			return pg.Invalid
		}
		return schedule.Scan(ctx, d, scope, time.Now())
	case "api", "worker", "dispatch":
		if len(args) != 1 {
			return pg.Invalid
		}
		return app.Serve(ctx, d, args[0])
	case "bootstrap", "enroll", "rotate":
		if len(args) != 3 {
			return pg.Invalid
		}
		info, e := os.Stat(args[2])
		if e != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0007 != 0 || info.Size() > 1<<20 {
			return pg.Invalid
		}
		b, e := os.ReadFile(args[2])
		if e != nil {
			return e
		}
		if args[0] == "bootstrap" && args[1] == "--config" {
			return auth.Bootstrap(ctx, d, b)
		}
		if args[0] == "enroll" && args[1] == "--config" {
			return auth.Enroll(ctx, d, b)
		}
		if args[0] == "rotate" {
			return auth.Rotate(ctx, d, args[1], strings.TrimSpace(string(b)))
		}
		return pg.Invalid
	case "gate":
		if (len(args) != 2 && len(args) != 4) || (len(args) == 4) != (args[1] == "open") {
			return pg.Invalid
		}
		expected := ""
		var deadline int64
		if len(args) == 4 {
			expected = args[2]
			var err error
			deadline, err = strconv.ParseInt(args[3], 10, 64)
			if err != nil || strconv.FormatInt(deadline, 10) != args[3] {
				return pg.Invalid
			}
		}
		m, err := d.ControlGate(ctx, args[1], expected, deadline)
		if err == nil {
			fmt.Println(pg.JSON(m))
		}
		return err
	}
	return pg.Invalid
}

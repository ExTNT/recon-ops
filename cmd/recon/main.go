package main

import (
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"log/slog"
	"os"
	"os/signal"
	"recon/internal/app"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/schedule"
	"recon/internal/store/pg"
	"strings"
	"syscall"
	"time"
)

var version = "dev"

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stderr, nil)))
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "recon check|version|migrate|bootstrap|rotate|gate|cleanup|api|worker|scan|dispatch")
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
	case "bootstrap", "rotate":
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
		if args[0] == "rotate" {
			return auth.Rotate(ctx, d, args[1], strings.TrimSpace(string(b)))
		}
		return pg.Invalid
	case "gate":
		if len(args) != 2 {
			return pg.Invalid
		}
		return d.Tx(ctx, func(t pgx.Tx) error {
			action := args[1]
			if action != "status" {
				if action != "freeze" && action != "open" {
					return pg.Invalid
				}
				if action == "open" {
					var blocked bool
					if e := t.QueryRow(ctx, `select exists(select 1 from outbox where state='UNKNOWN') or exists(select 1 from day_control d join report r on d.current_report_id=r.id where r.state<>'CURRENT')`).Scan(&blocked); e != nil {
						return e
					}
					if blocked {
						return pg.Frozen
					}
				}
				if e := pg.One(ctx, t, `update system_gate set frozen=$1,boot_id=$2,reason=$3,version=version+1 where instance_id=$4`, action == "freeze", c.Boot, action, c.Instance); e != nil {
					return e
				}
				if e := pg.Audit(ctx, t, "", "system", pg.Token(), "GATE_"+action, pg.Object{"boot": c.Boot, "at": time.Now().UTC()}); e != nil {
					return e
				}
			}
			m, e := pg.Get(ctx, t, "select * from system_gate")
			if e == nil {
				fmt.Println(pg.JSON(m))
			}
			return e
		})
	}
	return pg.Invalid
}

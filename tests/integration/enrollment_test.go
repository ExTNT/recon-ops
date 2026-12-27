package integration

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/httpapi"
	"recon/internal/store/pg"
)

func TestAccountEnrollment(t *testing.T) {
	sock := os.Getenv("RECON_TEST_SOCKET")
	if sock == "" {
		t.Skip("requires private PostgreSQL service")
	}
	if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock || strings.ContainsAny(sock, " '") {
		t.Fatal("unknown test socket")
	}
	ctx := t.Context()
	cfg := config.Runtime{Instance: "accounts-test", Root: t.TempDir(), Version: "accounts-build", Boot: "test-boot", Pool: 6, DSN: "host=" + sock + " dbname=recon_accounts_test user=recon_owner sslmode=disable"}
	owner, err := pg.Open(ctx, cfg)
	must(t, err)
	defer owner.Close()
	must(t, owner.Migrate(ctx, true))
	seed := auth.Seed{Scope: scope, Mode: "TEST", Users: []auth.User{
		{Username: "admin", Person: "alice", Password: pg.Token(), Roles: []string{"ADMIN"}},
		{Username: "review", Person: "bob", Password: pg.Token(), Roles: []string{"REVIEWER"}},
	}}
	must(t, auth.Bootstrap(ctx, owner, []byte(pg.JSON(seed))))
	_, err = owner.Exec(ctx, "update system_gate set frozen=false")
	must(t, err)
	cfg.DSN = strings.Replace(cfg.DSN, "user=recon_owner", "user=recon_app", 1)
	d, err := pg.Open(ctx, cfg)
	must(t, err)
	defer d.Close()
	api := client{t, httpapi.New(d), map[string]string{}}
	login := func(u auth.User, status int) string {
		t.Helper()
		m := api.call("", "sessions", M{"username": u.Username, "password": u.Password}, "", status)
		if status == 200 {
			return m["token"].(string)
		}
		return ""
	}
	for _, u := range seed.Users {
		api.tokens[u.Username] = login(u, 200)
	}
	user := auth.User{Username: "newhire", Person: "new_staff", Password: pg.Token(), Roles: []string{}}
	request := func(u auth.User, mode string) []byte {
		return []byte(pg.JSON(auth.Seed{Scope: scope, Mode: mode, Users: []auth.User{u}}))
	}
	elevated := user
	elevated.Roles = []string{"OPS"}
	for _, bad := range [][]byte{request(elevated, "TEST"), request(user, "SHADOW"), []byte(pg.JSON(seed))} {
		if auth.Enroll(ctx, owner, bad) == nil {
			t.Fatal("accepted invalid account or grant")
		}
	}
	count(t, owner, "principal", 2)
	if auth.Enroll(ctx, d, request(user, "TEST")) == nil {
		t.Fatal("runtime provisioned an identity")
	}
	must(t, auth.Enroll(ctx, owner, request(user, "TEST")))
	if auth.Enroll(ctx, owner, request(user, "TEST")) == nil {
		t.Fatal("overwrote a previously provisioned account")
	}
	count(t, d, "role_grant where username='newhire'", 0)
	count(t, d, "audit_event where action='ENROLL' and scope_id='TEST01' and detail->>'username'='newhire'", 1)
	login(user, 401)
	grant := func(enabled bool) {
		t.Helper()
		m := api.call("admin", "config-versions", M{"reason": "isolated handoff", "grant": M{"username": "newhire", "role": "AUDITOR", "enabled": enabled}}, "", 200)
		if enabled {
			login(user, 401)
		}
		id := fmt.Sprint(m["id"])
		api.call("review", "config-versions/"+id+"/approve", M{"version": m["version"], "reason": "independent acceptance"}, "", 200)
	}
	grant(true)
	api.tokens[user.Username] = login(user, 200)
	api.call(user.Username, "dashboard", nil, "", 200)
	api.call(user.Username, "replay-previews", M{"business_date": day, "mode": "RETRY"}, "", 403)
	changed := user
	changed.Password = pg.Token()
	must(t, auth.Rotate(ctx, owner, user.Username, changed.Password))
	api.call(user.Username, "dashboard", nil, "", 401)
	login(user, 401)
	api.tokens[user.Username] = login(changed, 200)
	grant(false)
	api.call(user.Username, "dashboard", nil, "", 401)
	login(changed, 401)
	count(t, d, "session where username='newhire' and not revoked", 0)
	count(t, d, "audit_event where action='ROTATE'", 1)
	var exposed bool
	must(t, owner.QueryRow(ctx, `select exists(select 1 from audit_event where strpos(detail::text,$1)>0 or strpos(detail::text,$2)>0)`, user.Password, changed.Password).Scan(&exposed))
	if exposed {
		t.Fatal("credential in audit")
	}
	alias := auth.User{Username: "second_account", Person: "ALICE", Password: pg.Token(), Roles: []string{}}
	must(t, auth.Enroll(ctx, owner, request(alias, "TEST")))
	if e := d.Tx(ctx, func(tx pgx.Tx) error { return auth.Independent(ctx, tx, "admin", "second_account") }); !errors.Is(e, pg.Forbidden) {
		t.Fatal("same person was independent", e)
	}
}

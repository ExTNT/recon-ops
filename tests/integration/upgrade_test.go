package integration

import (
	"os"
	"recon/db"
	"recon/internal/config"
	"recon/internal/store/pg"
	"recon/tests/standalone"
	"testing"
)

// Build a previous schema from the first seven SQL migrations, then force
// the next DDL to fail. Verify rollback and intact historical records.
func TestUpgrade(t *testing.T) {
	dir := os.Getenv("RECON_UPGRADE_DATA")
	if dir == "" {
		t.Skip("requires independent recovery instance")
	}
	ctx := t.Context()
	p, e := standalone.Open(ctx, dir)
	must(t, e)
	defer p.Close()
	d := pg.DB{Pool: p, C: config.Runtime{Instance: "upgrade", Boot: "isolated"}}
	exec := func(q string, a ...any) { t.Helper(); _, e := p.Exec(ctx, q, a...); must(t, e) }
	exec("create role recon_app;create role recon_read;create role recon_backup;create table foreign_data(id int)")
	if d.Migrate(ctx, true) == nil {
		t.Fatal("initialized unknown database")
	}
	exec("create table schema_migration(version int primary key,checksum text not null)")
	files, e := db.SQL.ReadDir("migrations")
	must(t, e)
	for i, x := range files[:7] {
		data, e := db.SQL.ReadFile("migrations/" + x.Name())
		must(t, e)
		exec(string(data))
		exec("insert into schema_migration values($1,$2)", i+1, pg.Hash(string(data)))
	}
	exec("insert into system_gate(instance_id,boot_id) values('upgrade','initial');insert into audit_event(actor,request_id,action,detail) values('system','preserved','TEST','{}');create table recovery_point(occupied boolean)")
	if d.Migrate(ctx, false) == nil {
		t.Fatal("expected DDL collision")
	}
	count(t, &d, "schema_migration", 7)
	count(t, &d, "audit_event where request_id='preserved'", 1)
	exec("alter table recovery_point rename to occupied_name")
	exec(`insert into scope(id,mode) values('AAA','TEST'),('BBB','SHADOW');
          insert into principal(username,person,hash) values('legacy_a','legacy_a','x'),('legacy_b','legacy_b','x'),('unknown','unknown','x');
          insert into role_grant values('legacy_a','AAA','ADMIN');
          insert into config_version(scope_id,grant_change,reason,actor,version,state)
          values ('BBB','{"username":"legacy_b","role":"OPS","enabled":false}','removed','system',1,'APPROVED'),
                 ('AAA','{"username":"unknown","role":"OPS","enabled":true}','draft','system',1,'PENDING')`)
	if d.Migrate(ctx, false) == nil {
		t.Fatal("guessed account mode from an unapproved draft")
	}
	count(t, &d, "schema_migration", 7)
	count(t, &d, "information_schema.columns where table_name='principal' and column_name='provision_mode'", 0)
	exec("insert into role_grant values('unknown','AAA','AUDITOR')")
	must(t, d.Migrate(ctx, false))
	must(t, d.Migrate(ctx, false))
	must(t, d.Ready(ctx))
	count(t, &d, "principal where (username='legacy_b' and provision_mode='SHADOW') or (username in ('legacy_a','unknown') and provision_mode='TEST')", 3)
	count(t, &d, "audit_event where request_id='preserved'", 1)
	exec("update schema_migration set checksum='invalid' where version=7")
	if d.Ready(ctx) == nil || d.Migrate(ctx, false) == nil {
		t.Fatal("checksum mismatch allowed")
	}
}

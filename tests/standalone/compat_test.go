package standalone_test

import (
	"os"
	"recon/internal/config"
	"recon/internal/store/pg"
	"recon/tests/standalone"
	"testing"
)

func TestFreshStandaloneMigration(t *testing.T) {
	dir := os.Getenv("RECON_STANDALONE_NEW")
	if dir == "" {
		t.Skip("requires empty test cluster")
	}
	ctx := t.Context()
	p, e := standalone.Open(ctx, dir)
	if e != nil {
		t.Fatal(e)
	}
	defer p.Close()
	if _, e = p.Exec(ctx, "CREATE ROLE recon_app; CREATE ROLE recon_read; CREATE ROLE recon_backup;"); e != nil {
		t.Fatal(e)
	}
	db := pg.DB{Pool: p, C: config.Runtime{Instance: "test-standalone", Boot: "test-boot"}}
	if e = db.Migrate(ctx, true); e != nil {
		t.Fatal(e)
	}
	if e = db.Migrate(ctx, false); e != nil {
		t.Fatal(e)
	}
	if e = db.Ready(ctx); e != nil {
		t.Fatal(e)
	}
}

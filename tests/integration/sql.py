"""Exercise real PostgreSQL 16 in single-user mode even on hosts without sockets."""
import glob, pathlib, subprocess, sys
files=sorted(glob.glob("db/migrations/*.sql"))
assert len(files)>=7
sql="CREATE ROLE recon_app; CREATE ROLE recon_read; CREATE ROLE recon_backup; CREATE TABLE schema_migration(version int primary key,checksum text);\n"
for path in files:
 sql+="BEGIN;\n"+pathlib.Path(path).read_text()+f"\nINSERT INTO schema_migration values({int(path.split('/')[-1][:3])},'test'); COMMIT;\n"
from prepare import check
positions = pathlib.Path("deploy/backup/sequences.sql").read_text().strip().removesuffix(";")
sql+="DO $probe$ BEGIN IF (\n"+positions+"\n) IS DISTINCT FROM TRUE THEN RAISE EXCEPTION 'empty sequence check'; END IF; END $probe$;\n"
sql+=check()
sql+=pathlib.Path("tests/integration/constraints.sql").read_text()
sql+="""DO $$BEGIN
 IF has_any_column_privilege('recon_read','scope','SELECT') OR
    NOT has_table_privilege('recon_read','system_gate','SELECT') THEN
    RAISE EXCEPTION 'read probe privileges changed';
 END IF;
END$$;
"""
sql+="\nSET ROLE recon_read;\n"+pathlib.Path("deploy/backup/assert.sql").read_text()+"\nRESET ROLE;\n"
decision=pathlib.Path("deploy/backup/review-day.sql").read_text()
for k,v in {"scope":"alpha","day":"2026-12-18","version":"1","instance":"local","change":"test-case"}.items():
 decision=decision.replace(":'"+k+"'","'"+v+"'")
sql+="INSERT INTO day_control(scope_id,business_date,frozen) VALUES('alpha','2026-12-18',true);\n"+decision
sql+="DO $$BEGIN IF NOT EXISTS(SELECT FROM audit_event WHERE action='DAY_REVIEWED') THEN RAISE EXCEPTION 'audit absent'; END IF;END$$;"
sql+="\nSELECT 'SQL_OK'::text AS result;\n"
r=subprocess.run(["postgres","--single","-j","-D",sys.argv[1],"-c","logging_collector=off","postgres"],input=sql.replace("\n\n","\n")+"\n",capture_output=True,text=True)
if r.returncode or "ERROR:" in r.stderr or "FATAL:" in r.stderr or "SQL_OK" not in r.stdout:
 print(r.stderr[:2500],r.stdout[-500:]);sys.exit(1)
print("PostgreSQL 16 standalone schema, grants and constraints PASS",len(files))

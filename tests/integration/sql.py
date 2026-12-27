"""Exercise real PostgreSQL 16 in single-user mode even on hosts without sockets."""
import glob, pathlib, subprocess, sys
files=sorted(glob.glob("db/migrations/*.sql"))
assert len(files)>=7
sql="CREATE ROLE recon_app; CREATE ROLE recon_read; CREATE ROLE recon_backup; CREATE TABLE schema_migration(version int primary key,checksum text);\n"
for path in files:
 sql+="BEGIN;\n"+pathlib.Path(path).read_text()+f"\nINSERT INTO schema_migration values({int(path.split('/')[-1][:3])},'test'); COMMIT;\n"
from prepare import check
sql+=check()
sql+=pathlib.Path("tests/integration/constraints.sql").read_text()
sql+="\nSET ROLE recon_read;\n"+pathlib.Path("deploy/backup/assert.sql").read_text()+"\nRESET ROLE;\n"
sql+="\nSELECT 'SQL_OK'::text AS result;\n"
r=subprocess.run(["postgres","--single","-j","-D",sys.argv[1],"-c","logging_collector=off","postgres"],input=sql.replace("\n\n","\n")+"\n",capture_output=True,text=True)
if r.returncode or "ERROR:" in r.stderr or "FATAL:" in r.stderr or "SQL_OK" not in r.stdout:
 print(r.stderr[:2500],r.stdout[-500:]);sys.exit(1)
print("PostgreSQL 16 standalone schema, grants and constraints PASS",len(files))

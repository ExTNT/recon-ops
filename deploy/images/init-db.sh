#!/usr/bin/env bash
set -euo pipefail
psql -X -v ON_ERROR_STOP=1 -U postgres -d recon <<'SQL'
\getenv ownerpw OWNER_PASSWORD
\getenv apppw APP_PASSWORD
\getenv readpw READ_PASSWORD
\getenv backuppw BACKUP_PASSWORD
CREATE ROLE recon_owner LOGIN PASSWORD :'ownerpw';
CREATE ROLE recon_app LOGIN PASSWORD :'apppw';
CREATE ROLE recon_read LOGIN PASSWORD :'readpw';
CREATE ROLE recon_backup LOGIN PASSWORD :'backuppw';
REVOKE ALL ON DATABASE recon FROM PUBLIC;
GRANT CONNECT ON DATABASE recon TO recon_owner,recon_app,recon_read,recon_backup;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER DATABASE recon OWNER TO recon_owner;
ALTER SCHEMA public OWNER TO recon_owner;
GRANT pg_monitor TO recon_read;
GRANT pg_read_all_data TO recon_backup;
SQL

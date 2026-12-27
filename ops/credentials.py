"""Write once on a dedicated encrypted target; no credentials on stdout."""
import os
from pathlib import Path
import secrets

conf=Path('/etc/recon/credentials')
os.umask(0o077)
conf.mkdir(mode=0o700)
creds={k+'_PASSWORD':secrets.token_hex(32) for k in ('POSTGRES','OWNER','APP','READ','BACKUP')}
with (conf/'database').open('x') as f:
    for key,value in creds.items():
        print(f'{key}={value}',file=f)
for name,role in [('migration','owner'),('application','app')]:
    with (conf/name).open('x') as f:
        print('RECON_DSN=postgresql://recon_'+role+':'+creds[role.upper()+'_PASSWORD']+'@db:5432/recon?sslmode=disable',file=f)

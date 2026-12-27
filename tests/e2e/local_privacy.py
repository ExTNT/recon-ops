"""Probe a local disposable stack, keeping exact session values in memory only."""
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re

from check_logs import check_logs


def verify(users, secrets):
    root = Path(os.environ['PGHOST'])
    if (root.parent != Path('/tmp') or root.resolve() != root or root.stat().st_uid != os.getuid()
            or root.stat().st_mode & 0o077 or not re.fullmatch(r'recon-stack\.[A-Za-z0-9]{8}', root.name)
            or Path(os.environ['RECON_ROOT']) != root/'volumes'
            or Path(os.environ['E2E_CONFIG']) != root/'seed'/'e2e.json'):
        raise ValueError("isolated stack required")
    config = json.loads((root/'seed/e2e.json').read_text())
    identity = 'stack_'+root.name.split('.')[1]
    if (config['instance'] != identity or config['scope_id'] != 'TEST01' or config['mode'] != 'TEST'
            or config['environment'] != 'isolated' or config['confirm'] != 'RUN-ISOLATED-E2E'
            or os.environ['RECON_INSTANCE'] != identity or os.geteuid() == 0):
        raise ValueError("identity mismatch")
    client = HTTPConnection("127.0.0.1", 18081, timeout=10)

    def send(method, route, expected, token="", body=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer "+token
        client.request(method, '/v1/'+route, json.dumps(body) if body else None, headers)
        response = client.getresponse()
        if response.status != expected or "no-store" not in response.getheader("Cache-Control", ""):
            raise ValueError("unexpected API status or caching policy")
        return json.loads(response.read())

    try:
        account = users['AUDITOR']
        session = send("POST","sessions",200,body={k:account[k] for k in ("username","password")})
        token = session["token"]
        if not re.fullmatch("[0-9a-f]{64}",token):
            raise ValueError("session response")
        secrets.extend([token.encode(),sha256(token.encode()).hexdigest().encode()])
        if send("GET","dashboard?scope_id=TEST01",200,token)["instance_id"] != identity:
            raise ValueError("wrong instance")
        send("GET","reports/2/download?scope_id=TEST01",403,token)
        send("DELETE","sessions/current",200,token)
        send("GET","me",401,token)
    finally:
        client.close()
    files, lines = check_logs(config, [root/'log',root/'state',root/'tomcat/logs'], secrets)
    return dict(log_files=files, log_lines=lines, api_logout_checked=True, unauthorized_download_denied=True)

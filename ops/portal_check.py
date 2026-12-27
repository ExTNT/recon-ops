"""Verify the actual local JSP and every browser asset against the installed WAR."""
from http.client import HTTPSConnection, HTTPException
from pathlib import Path
import re
import ssl
import sys
from time import monotonic
from zipfile import ZipFile, BadZipFile

ASSETS = {
    'portal.js': {'application/javascript', 'text/javascript'},
    'model.js': {'application/javascript', 'text/javascript'},
    'portal.css': {'text/css'},
    'logo.svg': {'image/svg+xml'},
    'icons.svg': {'image/svg+xml'},
}
LIMIT = 2 * 1024 * 1024


def check_asset(war, name, raw):
    if name not in ASSETS:
        raise ValueError("unexpected portal asset")
    path = 'assets/' + name
    if not raw or len(raw) > LIMIT or war.getinfo(path).file_size != len(raw) or war.read(path) != raw:
        raise ValueError("served asset differs from installed WAR")


def check_home(raw):
    doc = raw.decode('utf-8')
    tabs = re.findall(r'\bdata-tab="([^"]+)"', doc)
    if (tabs != ['home','files','batches','cases','reports','admin'] or '<%' in doc or
            not all(mark in doc for mark in ('<title>日终对账 · 证券运营中心</title>',
                     'id="login"','action="gateway/sessions"','name="username"',
                     'name="password"','href="assets/portal.css"','src="assets/portal.js"',
                     'src="assets/logo.svg"','href="assets/icons.svg#home"'))):
        raise ValueError("login form, navigation or assets missing")


def verify(war_path, ca_file):
    # Fixed loopback target, no cookies, HTTP proxy, authentication or redirects.
    # Recreate the connection per read since the reverse proxy may close idle sockets.
    tls = ssl.create_default_context(cafile=str(ca_file))
    began = monotonic()

    def fetch(path, types):
        client = HTTPSConnection("127.0.0.1",8443,timeout=20,context=tls)
        try:
            client.request("GET","/ops/"+path,headers={"Connection":"close"})
            answer = client.getresponse()
            if (answer.status != 200 or answer.headers.get_content_type() not in types
                    or answer.getheader('Set-Cookie') is not None
                    or 'no-store' not in answer.getheader('Cache-Control','').lower()):
                raise ValueError("unexpected page status, type or session state")
            raw = answer.read(LIMIT + 1)
            if not 0 < len(raw) <= LIMIT:
                raise ValueError("empty or oversized response")
            return raw
        finally:
            client.close()

    check_home(fetch('',{'text/html'}))
    first = monotonic()
    with ZipFile(war_path) as war:
        names = [p.filename[7:] for p in war.infolist()
                 if p.filename.startswith('assets/') and not p.is_dir()]
        if sorted(names) != sorted(ASSETS):
            raise ValueError("unknown or missing assets in WAR")
        for name, types in ASSETS.items():
            check_asset(war, name, fetch('assets/'+name,types))
    print(f'portal JSP, six tabs and {len(ASSETS)} WAR assets verified. '
          f'Home {(first-began)*1000:.1f} ms, total {(monotonic()-began)*1000:.1f} ms')


if __name__ == '__main__':
    if len(sys.argv)!=3:
        raise SystemExit("expected WAR and CA file")
    try:
        verify(Path(sys.argv[1]),Path(sys.argv[2]))
    except (OSError, ValueError, BadZipFile, KeyError, HTTPException) as exc:
        raise SystemExit('BLOCKED portal content verification failed ('+type(exc).__name__+')') from None

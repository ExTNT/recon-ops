"""Verify the actual local JSP and every browser asset against the installed WAR."""
from http.client import HTTPSConnection, HTTPException
from http.cookies import SimpleCookie, CookieError
import json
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


def _private(headers):
    return 'no-store' in (x.strip().lower() for x in headers.get('Cache-Control','').split(','))


def anonymous_session(status, headers, raw):
    cookie=SimpleCookie()
    try:
        cookie.load(headers.get('Set-Cookie',''))
    except CookieError:
        raise ValueError("unexpected anonymous cookie") from None
    item=cookie.get('RECONSESSION')
    if (status!=204 or raw or not _private(headers) or item is None or len(cookie)!=1
            or not item['secure'] or not item['httponly'] or item['samesite'].lower()!='strict'
            or item['path']!='/ops/' or item['domain'] or item['expires'] or item['max-age']
            or not re.fullmatch(r'[a-zA-Z0-9._-]{16,192}',item.value)
            or not re.fullmatch(r'[0-9a-f]{64}',headers.get('X-CSRF-Token',''))):
        raise ValueError("unexpected anonymous session state")
    return 'RECONSESSION='+item.value


def anonymous_denied(status, headers, raw):
    key=headers.get('X-Request-ID','')
    if (status!=401 or not _private(headers) or 'Set-Cookie' in headers
            or not re.fullmatch(r'[a-zA-Z0-9_-]{8,100}',key)
            or json.loads(raw)!={'code':'SESSION_REQUIRED','request_id':key}):
        raise ValueError("unexpected anonymous identity response")


def verify_session(tls):
    """Read the same unauthenticated handshake as a new browser. Keep no session."""
    start=monotonic()
    cookie=None
    for path in ('csrf','me'):
        client=HTTPSConnection('127.0.0.1',8443,timeout=20,context=tls)
        try:
            headers={'Connection':'close'}
            if cookie:
                headers['Cookie']=cookie
            client.request('GET','/ops/gateway/'+path,headers=headers)
            response=client.getresponse()
            raw=response.read(4097)
            if len(raw)>4096 or any(len(response.headers.get_all(k,[]))>1
                                     for k in ('Set-Cookie','X-CSRF-Token','X-Request-ID')):
                raise ValueError("unexpected anonymous response")
            if path=='csrf':
                cookie=anonymous_session(response.status,response.headers,raw)
                initialized=monotonic()
            else:
                anonymous_denied(response.status,response.headers,raw)
        finally:
            client.close()
    print(f'portal anonymous session and identity denial verified. '
          f'Init {(initialized-start)*1000:.1f} ms, denial {(monotonic()-initialized)*1000:.1f} ms')


def verify(war_path, ca_file):
    # Read static resources without a cookie, proxy, authentication or redirects.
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

    verify_session(tls)


if __name__ == '__main__':
    if len(sys.argv)!=3:
        raise SystemExit("expected WAR and CA file")
    try:
        verify(Path(sys.argv[1]),Path(sys.argv[2]))
    except (OSError, ValueError, BadZipFile, KeyError, HTTPException) as exc:
        raise SystemExit('BLOCKED portal content verification failed ('+type(exc).__name__+')') from None

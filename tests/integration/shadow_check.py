"""Private synthetic regression for shadow checks. Never creates site evidence."""
import csv
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SOURCE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(SOURCE/'ops'))
import shadow

DAYS=['2024-01-04','2024-01-05','2024-01-08','2024-01-09','2024-01-10']
FIXTURE=SOURCE/'tests/fixtures/offset'
# Independent arithmetic comes from §1.2 and the immutable trade rows, never
# from the database result or the application's report generator.
EXPECTED=b'{"result":"DIFF","count_a":2,"count_b":2,"matched":0,"different":2,"only_a":0,"only_b":0,"total_a_minor":"30000","total_b_minor":"30000","conserved":true}\n'
CONTROLS=b'kind,key,unit,a,b,diff_a,diff_b,delta\nAMOUNT,CNY,MINOR,30000,30000,30000,30000,0\nQUANTITY,000001,UNIT,200,200,200,200,0\n'
HEADER='key,kind,reasons,delta_minor,a_security_id,a_side,a_quantity,a_amount_minor,a_currency,a_status,a_part_no,a_line,b_security_id,b_side,b_quantity,b_amount_minor,b_currency,b_status,b_part_no,b_line\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def origin(date,side):
    raw=(FIXTURE/side/'trades-001.csv').read_bytes()
    new=raw.replace(b'2026-12-18',date.encode())
    manifest=(FIXTURE/side/'manifest.json').read_bytes()
    return digest(manifest.replace(b'2026-12-18',date.encode()).replace(digest(raw).encode(),digest(new).encode()))


def reference(root,date):
    path=root/'reference'/date
    path.mkdir(parents=True)
    rows=HEADER
    for line,trade,a,b in [(2,'T001',10000,11000),(3,'T002',20000,19000)]:
        rows+=f'TEST01/{date}/XTEST/{trade}/01,D,AMOUNT_MINOR,{a-b},000001,BUY,100,{a},CNY,FILLED,1,{line},000001,BUY,100,{b},CNY,FILLED,1,{line}\n'
    content={'differences.csv':rows.encode(),'control-totals.csv':CONTROLS,
             'summary.json':EXPECTED,'explanation.md':b'Synthetic only. T001 -1000 and T002 +1000 offset; quantities and both totals agree.\n'}
    for name,data in content.items():
        (path/name).write_bytes(data)
    return [digest(data) for data in content.values()]


def write_signed(root,name,raw,key):
    (root/name).write_bytes(raw)
    signature=(root/name).with_suffix('.sig')
    subprocess.run(['openssl','dgst','-sha256','-sign',key,'-out',signature],check=True,input=raw,timeout=10)


def keys(private):
    public=private.with_suffix('.pub')
    subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256','-out',private],check=True,timeout=10)
    subprocess.run(['openssl','pkey','-in',private,'-pubout','-out',public],check=True,timeout=10)
    return public


def regression(data,sock,root):
    assert sock.parent==Path('/tmp') and sock.name.startswith('recon-pg.') and sock.resolve()==sock
    assert sock.stat().st_uid==os.getuid() and sock.stat().st_mode & 0o077==0
    assert data.resolve()==data and (data/'reports/.recon-instance').read_bytes()==b'shadow-test'
    query=['psql','-XAtq','-h',sock,'-U','recon_owner','-d','recon_shadow_test','-v','ON_ERROR_STOP=1',
           '-v','shadow_scope=TEST01','-v','target_scope=NO_LIVE_SCOPE','-f',SOURCE/'db/shadow.sql']
    record=json.loads(subprocess.check_output(query,timeout=5))
    items={row['date']:row for row in record['candidates']}
    assert sorted(items)==DAYS and len(record['candidates'])==5
    assert record['mode']=='SHADOW' and not record['recipient'] and not record['delivered']
    calendar={}
    for i in range(15):
        d=(dt.date(2024,1,4)+dt.timedelta(days=i)).isoformat()
        calendar[d]='OPEN' if d in DAYS else 'CLOSED'
    calendar[DAYS[3]]='11:00'
    config=dict(timezone='Asia/Shanghai',start=DAYS[0],arrival='18:00',deadline='21:00',owner='shadow_ops',
                mapping='trade-csv/v1',calendar=calendar,confirmed=False,retention_days=30)
    pin=digest(Path(__file__).read_bytes())
    policy=dict(test_only=True,instance='shadow-test',scope_id='TEST01',production_scope=root.name,
                rule_id=1,config=config,release='shadow-test-build',engine_sha256=pin,start=DAYS[0],
                approved=True,independent_origin='authorized-manual')
    source_key=root/'synthetic-source.key'
    review_key=root/'synthetic-review.key'
    source=keys(source_key)
    review=keys(review_key)
    baseline=json.dumps(policy).encode()
    write_signed(root,'baseline.json',baseline,source_key)
    rows=[]
    for d in DAYS:
        diffs,controls,summary,note=reference(root,d)
        rows.append([d,origin(d,'A'),origin(d,'B'),diffs,controls,summary,items[d]['digest'],
                     max(1,items[d]['db_ms']),'0',note,'test_source','test_review',digest(baseline)])

    def seal(lines):
        csvtext=io.StringIO(newline='')
        writer=csv.writer(csvtext)
        writer.writerow(shadow.FIELDS)
        writer.writerows(lines)
        write_signed(root,'ledger.csv',csvtext.getvalue().encode(),review_key)

    def check(mode='five',sample=record,signer=review,fixture=True):
        shadow.verify(root,mode,'shadow-test','shadow-test-build',pin,'TEST01',
                      storage=data,source=source,review=signer,record=sample,fixture=fixture)

    rejections=0
    def denied(expected,**options):
        nonlocal rejections
        try:
            check(**options)
        except SystemExit as err:
            assert expected in str(err),str(err)
            rejections+=1
        else:
            raise AssertionError('expected rejection: '+expected)

    denied('test evidence',mode='prepare',fixture=False)
    check('prepare')
    seal(rows[:1])
    check('first')
    denied('exactly one or five')
    seal(rows)
    check()
    check('activate')
    # The source signer can release a different baseline for the same files.
    # Its initial approval must not carry forward the reviewer's older signature.
    changed=policy|dict(independent_origin='legacy-system')
    write_signed(root,'baseline.json',json.dumps(changed).encode(),source_key)
    denied('ledger baseline mismatch',mode='activate')
    write_signed(root,'baseline.json',baseline,source_key)
    seal(rows[:4]+[rows[4][:-1]+[digest(json.dumps(changed).encode())]])
    denied('ledger baseline mismatch')
    seal(rows)
    denied('no approved rule',mode='activate',sample=record|{'production_config':None})
    different=record['production_config']|{'calendar':calendar|{DAYS[3]:'OPEN'}}
    denied('calendar differs',mode='activate',sample=record|{'production_config':different})
    denied('independent reviewer key',signer=source)
    denied('delivery not disabled',sample=record|{'recipient':True})
    denied('delivery not disabled',sample=record|{'delivered':True})
    denied('ambiguous candidate',sample=record|{'candidates':record['candidates'][:-1]})
    denied('rule or build changed',sample=record|{'candidates':[x|{'build':'obsolete'} for x in record['candidates']]})
    seal(rows[:1]+rows[:1]+rows[2:])
    denied('non-continuous ledger')
    seal([rows[0][:8]+['1']+rows[0][9:]]+rows[1:])
    denied('unexplained differences')
    explanation=root/'reference'/DAYS[0]/'explanation.md'
    approved_note=explanation.read_bytes()
    for invalid in (b'', ' \n\t　'.encode(),b'\xff',b'Signed\x00note',b'Note\xe4\xb8'):
        explanation.write_bytes(invalid)
        seal([rows[0][:9]+[digest(invalid)]+rows[0][10:]]+rows[1:])
        denied('invalid explanation')
    explanation.write_bytes(approved_note)
    seal(rows)
    p=root/'reference'/DAYS[-1]/'differences.csv'
    p.write_bytes(p.read_bytes().replace(b'-1000',b'-1001'))
    denied('differences differs')
    with (root/'ledger.csv').open('ab') as fp:
        fp.write(b' ')
    denied('signature verification')
    print(f'TEST ONLY: 5 shadow candidates, independent offset controls, one shadow approval, zero dispatches; {rejections} rejection paths including replaced baseline, mixed ledger and invalid notes, frozen target comparison.')


if __name__=='__main__':
    with TemporaryDirectory(prefix='recon-shadow-test-') as tmp:
        root=Path(tmp)/'NO_LIVE_SCOPE'
        root.mkdir()
        regression(Path(sys.argv[1]),Path(sys.argv[2]),root)

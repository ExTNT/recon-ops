"""Reconcile a signed independent ledger with database-backed candidates."""
import codecs
import csv
import hashlib
import io
from zoneinfo import ZoneInfo
import datetime as dt
import json
from pathlib import Path
import re
import sys

from point import verify_refs
from release import checksum, require
from signed_record import public_identity,record as decode,reviewers,verified_bytes


SOURCE=Path('/etc/recon/shadow-source.pub')
REVIEW=Path('/etc/recon/shadow-review.pub')
FIELDS='business_date,source_a,source_b,differences,controls,summary,report,elapsed_ms,unexplained,explanation,operator,reviewer,baseline_sha256'.split(',')


def policy_record(root,source=SOURCE,*,fixture=False):
    raw=verified_bytes(root/'baseline.json',root/'baseline.sig',source)
    policy=decode(raw)
    # No environment or CLI option enables fixtures on the installed path.
    require(policy.get('test_only',False) is fixture and
            (not fixture or source!=SOURCE and source.parent==root),
            'test evidence is not a site baseline')
    # Hash the same bytes that were verified, never a subsequent read of the path.
    return policy,hashlib.sha256(raw).hexdigest()


def ledger(text):
    reader=csv.DictReader(io.StringIO(text,newline=''),strict=True)
    require(reader.fieldnames==FIELDS,'ledger header must match contract')
    rows=list(reader)
    require(all(None not in row and None not in row.values() for row in rows),'ledger column count')
    return rows


def check_target(config,target,first,last):
    require(isinstance(target,dict) and target.get('confirmed') is True and
            type(target.get('retention_days')) is int and target['retention_days']>0,
            'production scope has no approved rule')
    for k in ('timezone','mapping','arrival','deadline'):
        require(config[k]==target.get(k),'production policy differs on '+k)
    cursor=dt.date.fromisoformat(first)
    while cursor.isoformat()<=last:
        day=cursor.isoformat()
        require(config['calendar'][day]==target['calendar'].get(day),
                'production calendar differs on '+day)
        cursor+=dt.timedelta(days=1)


def days(calendar, start, needed):
    cursor=dt.date.fromisoformat(start)
    selected=[]
    while len(selected)<needed:
        d=cursor.isoformat()
        require(d in calendar,'calendar gap '+d)
        if calendar[d]!='CLOSED':
            require(calendar[d]=='OPEN' or re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',calendar[d]),'calendar time')
            selected.append(d)
        cursor+=dt.timedelta(days=1)
    return selected


def check_explanation(path,expected):
    require(path.is_file() and path.resolve()==path,'missing explanation')
    # The signed note may be large. Check text and hash the same stream.
    decoder=codecs.getincrementaldecoder('utf-8-sig')()
    sha=hashlib.sha256()
    content=False
    try:
        with path.open('rb') as note:
            while True:
                block=note.read(65536)
                text=decoder.decode(block,final=not block)
                require('\0' not in text,'invalid explanation')
                if not content:
                    content=any(c.isprintable() and not c.isspace() for c in text)
                if not block:
                    break
                sha.update(block)
    except UnicodeDecodeError:
        require(False,'invalid explanation')
    require(content and sha.hexdigest()==expected,'invalid explanation')


def check_row(row, item, date, policy, root, storage):
    require(row['business_date']==date and item['date']==date,'non-continuous ledger')
    reviewers(row['operator'],row['reviewer'])
    require(row['unexplained']=='0','unexplained differences')
    require(item['rule']==policy['rule_id'] and item['build']==policy['release'],'rule or build changed')
    require(re.fullmatch('[1-9][0-9]{0,5}',row['elapsed_ms']) and
            0<=item['db_ms']<=int(row['elapsed_ms'])<=900000,'time not measured from arrival')
    require(row['report']==item['digest'] and row['source_a']==item['a'] and row['source_b']==item['b'],'source or report changed')
    require(item['artifact'].startswith(policy['scope_id']+'/'+date+'/'),'wrong output area')
    refs = ['reports|'+item['artifact']+'|'+item['digest'],
            'archive|'+item['archive_a']+'|'+item['a'], 'archive|'+item['archive_b']+'|'+item['b']]
    verify_refs(storage,refs)
    report=storage/'reports'/item['artifact']
    baseline=root/'reference'/date
    require(baseline.resolve()==baseline,'independent evidence required')
    for field,name in [('differences','differences.csv'),('controls','control-totals.csv'),('summary','summary.json')]:
        f=baseline/name
        require(f.is_file() and f.resolve()==f and not f.samefile(report/name),'independent comparator required')
        require(row[field]==checksum(f)==checksum(report/name),field+' differs on '+date)
    check_explanation(baseline/'explanation.md',row['explanation'])


def verify(root, mode, instance, release, pin, scope, *, storage, source, review, record, fixture=False):
    require(mode in ('prepare','first','five','activate'),'unrecognized shadow check')
    policy,baseline_digest=policy_record(root,source,fixture=fixture)
    require(policy['instance']==instance and policy['scope_id']==scope==record['scope_id'],'scope or host mismatch')
    require(policy['production_scope']==root.name and scope!=root.name,'invalid mapping')
    require(policy['independent_origin'] in ('authorized-manual','legacy-system') and policy['approved'] is True,'independent authorization')
    require(record['mode']=='SHADOW' and not record['delivered'] and not record['recipient'],'delivery not disabled')
    require(type(policy['rule_id']) is int and policy['rule_id']==record['rule_id'] and policy['release']==release and policy['engine_sha256']==pin,'different frozen version')
    require(record['config']==policy['config'],'approved mapping, calendar or policy mismatch')
    requested=days(policy['config']['calendar'],policy['start'],1 if mode=='first' else 5)
    if mode=='prepare':
        print('approved shadow calendar and publication isolation verified',scope)
        return
    today=dt.datetime.now(ZoneInfo(record['config']['timezone'])).date().isoformat()
    require(requested[-1]<=today,'future business date')
    if mode=='activate':
        check_target(policy['config'],record.get('production_config'),policy['start'],requested[-1])
    require(public_identity(source)!=public_identity(review),'independent reviewer key required')
    rows=ledger(verified_bytes(root/'ledger.csv',root/'ledger.sig',review).decode('utf-8'))
    require(len(rows)==len(requested),'exactly one or five verified dates required')
    require(all(r['baseline_sha256']==baseline_digest for r in rows),'ledger baseline mismatch')
    for row,date in zip(rows,requested,strict=True):
        items=[i for i in record['candidates'] if i['date']==date]
        require(len(items)==1,'missing or ambiguous candidate on '+date)
        check_row(row,items[0],date,policy,root,storage)
    print('checked signed records',scope,requested,'independent business acceptance still required')


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='scope':
        policy,_=policy_record(Path(sys.argv[2]))
        print(policy['scope_id'])
    else:
        verify(Path(sys.argv[1]),*sys.argv[2:],storage=Path('/srv/recon'),source=SOURCE,review=REVIEW,
               record=json.load(sys.stdin))

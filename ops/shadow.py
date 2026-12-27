"""Reconcile a signed independent ledger with database-backed candidates."""
import csv
import datetime as dt
import json
from pathlib import Path
import re
import sys

from point import verify_refs
from release import checksum, require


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


def check_row(row, item, date, policy, root):
    require(row['business_date']==date and item['date']==date,'non-continuous ledger')
    require(row['reviewer']!=row['operator'] and row['operator'] and row['reviewer'] and row['unexplained']=='0','independent review')
    require(item['rule']==policy['rule_id'] and item['build']==policy['release'],'rule or build changed')
    require(0<int(row['elapsed_ms'])<=900000 and int(row['elapsed_ms'])>=item['db_ms'],'time not measured from arrival')
    require(row['report']==item['digest'] and row['source_a']==item['a'] and row['source_b']==item['b'],'source or report changed')
    require(item['artifact'].startswith(policy['scope_id']+'/'+date+'/'),'wrong output area')
    refs = ['reports|'+item['artifact']+'|'+item['digest'],
            'archive|'+item['archive_a']+'|'+item['a'], 'archive|'+item['archive_b']+'|'+item['b']]
    verify_refs(Path('/srv/recon'),refs)
    report=Path('/srv/recon/reports')/item['artifact']
    baseline=root/'reference'/date
    require(baseline.resolve()==baseline,'independent evidence required')
    for field,name in [('differences','differences.csv'),('controls','control-totals.csv'),('summary','summary.json')]:
        f=baseline/name
        require(f.resolve()==f and not f.samefile(report/name),'independent comparator required')
        require(row[field]==checksum(f)==checksum(report/name),field+' differs on '+date)
    note=baseline/'explanation.md'
    require(note.stat().st_size>0 and note.resolve()==note and row['explanation']==checksum(note),'missing explanation')


def main(root, mode, instance, release, pin, scope):
    policy=json.loads((root/'baseline.json').read_text())
    record=json.load(sys.stdin)
    require(policy['instance']==instance and policy['scope_id']==scope==record['scope_id'],'scope or host mismatch')
    require(policy['production_scope']==root.name and scope!=root.name,'invalid mapping')
    require(policy['independent_origin'] in ('authorized-manual','legacy-system') and policy['approved'] is True,'independent authorization')
    require(record['mode']=='SHADOW' and not record['delivered'] and not record['recipient'],'delivery not disabled')
    require(policy['rule_id']==record['rule_id'] and policy['release']==release and policy['engine_sha256']==pin,'different frozen version')
    require(record['config']==policy['config'],'approved mapping, calendar or policy mismatch')
    requested=days(policy['config']['calendar'],policy['start'],1 if mode=='first' else 5)
    if mode=='prepare':
        print('approved shadow calendar and publication isolation verified',scope)
        return
    require(requested[-1]<=dt.date.today().isoformat(),'future business date')
    with (root/'ledger.csv').open(newline='') as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==len(requested),'exactly one or five verified dates required')
    for row,date in zip(rows,requested,strict=True):
        items=[i for i in record['candidates'] if i['date']==date]
        require(len(items)==1,'missing or ambiguous candidate on '+date)
        check_row(row,items[0],date,policy,root)
    print('checked signed records',scope,requested,'independent business acceptance still required')


if __name__=='__main__':
    main(Path(sys.argv[1]),*sys.argv[2:])

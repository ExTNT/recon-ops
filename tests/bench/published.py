"""Measure case queries and transitions after approving large synthetic reports."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from live import SCOPE, TOP, Session, require, scan, setup, sql, sync


def inputs(root, day, rows, revision, mode):
    with tempfile.TemporaryDirectory(dir=root/'inbox') as tmp:
        data = Path(tmp)/'source'
        subprocess.run([TOP/'bin/recon-load', '-input', data, '-scope', SCOPE, '-business-date', day,
                        '-version', str(revision), '-mode', mode, '-rows', str(rows), '-parts', '6'],
                       check=True, timeout=300)
        for side in ('A', 'B'):
            dest = root/'inbox'/SCOPE/day/side
            dest.mkdir(parents=True, exist_ok=True)
            (data/side).rename(dest/str(revision))
            sync(dest)
    scan()


def ready(reviewer, day, revision):
    for _ in range(900):
        rows = reviewer.get(f'batches?scope_id={SCOPE}&business_date={day}')['items']
        if rows and rows[0]['revision'] == revision:
            row = rows[0]
            require(row['state'] in ('QUEUED', 'RUNNING', 'REVIEW_PENDING'), 'batch failed')
            if row['state'] == 'REVIEW_PENDING':
                return reviewer.get(f'candidates/{row["candidate_id"]}?scope_id={SCOPE}')
        time.sleep(1)
    raise SystemExit("candidate timeout")


def main(pid, size):
    rows = {'published': 1500000, 'published-small': 100000}[size]
    root, _, keys, (day,), reviewer = setup(pid, 1)
    handler = Session(keys, 'HANDLER')
    assignee = next(u['username'] for u in keys['users'] if u['roles'] == ['HANDLER'])
    path = TOP/'tests/bench'/datetime.now(timezone.utc).strftime('published-%Y%m%dT%H%M%SZ.ndjson')
    print('TEST scopes only, no recipient grants', path.name, 'rows per source', rows, flush=True)
    with path.open("x") as log:
        def measure(metric, actor, endpoint, body=None):
            start = time.monotonic()
            ok = False
            try:
                reply = actor.get(endpoint, body)
                ok = True
                return reply
            finally:
                ms = (time.monotonic()-start)*1000
                print(metric, f'{ms:.2f} ms', 'HTTP OK' if ok else 'failed', flush=True)
                log.write(json.dumps(dict(metric=metric, revision=revision, ok=ok, ms=ms, rows_per_source=rows))+'\n')
                log.flush()
                os.fsync(log.fileno())

        def dashboard(metric, expected):
            result = measure(metric, handler, f'dashboard?scope_id={SCOPE}')
            require(result['open_cases'] == expected, 'dashboard count')
            return result

        def cases(metric, params=''):
            return measure(metric, handler, f'cases?scope_id={SCOPE}&business_date={day}&limit=50'+params)

        def submit(actor, metric, record, action, **extra):
            return measure(metric, actor, f'cases/{record["id"]}/events',
                           dict(scope_id=SCOPE, action=action, reason='synthetic control',
                                version=record['version'], **extra))

        for revision, mode in enumerate(('all', 'match'), 1):
            print('processing', day, 'revision', revision, mode, flush=True)
            inputs(root, day, rows, revision, mode)
            candidate = ready(reviewer, day, revision)
            require(candidate['summary']['conserved'] and candidate['summary']['different'] ==
                    (rows if revision == 1 else 0), 'conservation')
            sql('analyze recon_case; analyze case_occurrence; analyze stage_diff')
            before = dashboard('before_approval', 0 if revision == 1 else rows-1)
            require(before['pending_reviews'] == 1, 'pending count')
            if revision == 1:
                require(cases('no_visibility')['items'] == [], 'unapproved cases visible')
            body = {key: candidate[key] for key in ('snapshot_id', 'digest', 'version', 'expected_current_report_id')}
            report = measure('approve', reviewer, f'candidates/{candidate["id"]}/approve',
                             dict(scope_id=SCOPE, reason='isolated verification', **body))
            require(report['state'] == 'PUBLISHED', 'not approved')
            dashboard('after_approval', rows)
            state = 'OPEN' if revision == 1 else 'DISAPPEARED'
            first = cases('first_page', '&state='+state)
            require(len(first['items']) == 50 and first['next_cursor'], 'first page')
            second = cases('next_page', '&state='+state+'&cursor='+first['next_cursor'])
            require(len(second['items']) == 50 and second['items'][0]['id'] < first['items'][-1]['id'], 'cursor')
            require(not cases('empty_reason', '&reason=SECURITY_ID')['items'], 'unexpected security mismatch')
            amount = cases('amount_page', '&reason=AMOUNT_MINOR')
            require(len(amount['items']) == 50 and amount['next_cursor'], 'missing amount cases')
            if revision == 2:
                previous = amount['items'][-1]['id']
                for _ in range(22):
                    amount = cases('amount_next', '&reason=AMOUNT_MINOR&cursor='+amount['next_cursor'])
                    require(len(amount['items']) == 50 and amount['items'][0]['id'] < previous
                            and amount['next_cursor'], 'reason cursor stopped at the probe size')
                    previous = amount['items'][-1]['id']
            if revision == 1:
                pending = submit(handler, 'assign', first['items'][0], 'ASSIGN', assignee=assignee)
                reviewed = submit(handler, 'submit', pending, 'SUBMIT')
                closed = submit(reviewer, 'close', reviewed, 'CLOSE')
                require(closed['state'] == 'CLOSED', 'closure')
                dashboard('after_closure', rows-1)
                require([entry['id'] for entry in cases('single_closed', '&state=CLOSED')['items']] ==
                        [closed['id']], 'closure filter')
                require(not cases('empty_state', '&state=REOPENED')['items'], 'spurious reopened cases')
            else:
                require(first['items'][0]['state'] == 'DISAPPEARED', 'disappeared review')
                confirmed = submit(reviewer, 'confirm_disappearance', first['items'][0], 'CLOSE')
                dashboard('after_confirmation', rows-1)
                for name in ('OPEN', 'REOPENED', 'ASSIGNED', 'SUBMITTED'):
                    require(not cases('empty_'+name.lower(), '&state='+name)['items'],
                            'unexpected state after disappearance')
                require(len(cases('still_closed', '&state=CLOSED')['items']) == 1, 'closed after correction')
                returned = submit(reviewer, 'return_disappearance', first['items'][1], 'RETURN')
                reopened = submit(reviewer, 'reopen_disappearance', confirmed, 'REOPEN')
                for name, record in [('OPEN', returned), ('REOPENED', reopened)]:
                    require([item['id'] for item in cases('manual_'+name.lower(), '&state='+name)['items']]
                            == [record['id']], 'missing manual transition')
                    require([item['id'] for item in cases('manual_amount_'+name.lower(),
                            '&state='+name+'&reason=AMOUNT_MINOR')['items']] == [record['id']], 'reason lost a review')
                dashboard('all_open', rows)
            require(sql('select count(*) from outbox') == sql('select count(*) from delivery') == '0',
                    'unexpected dispatch')
        require(sql("select count(*), count(*) filter(where state='CURRENT') from report") == '2|1',
                'unexpected report revisions')
        print("reason index scans", sql("select idx_scan from pg_stat_user_indexes where indexrelname='case_reason'"))
        print("verified closure, disappearance and one current revision without dispatch")


if __name__ == '__main__':
    main(*sys.argv[1:])

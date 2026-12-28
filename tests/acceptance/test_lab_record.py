import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from ops import lab_record


class LabRecord(unittest.TestCase):
    def test_host_backend_bound_to_real_guest_profile(self):
        events=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        def read(*inputs):
            return lab_record.measured([events[0], *inputs]+events[1:],
                                       'test-lab-reboot','compact','1.0.0-lab.12',None)
        compact='Guest TCG 4 vCPU 8448 MiB host memory anonymous'
        standard='Guest TCG 8 vCPU 16384 MiB host memory file'
        self.assertNotIn('guest_resources',read())
        self.assertEqual(lab_record.safe_line(standard),standard)
        self.assertIsNone(lab_record.safe_line(standard+'/tmp/private'))
        self.assertEqual(read(compact)['guest_resources'],
                         {'vcpus':4,'memory_mib':8448,'host_backend':'anonymous'})
        for inputs in [(standard,),(compact,compact),(compact.replace('anonymous','file'),),
                       (compact.replace('8448','16384'),)]:
            with self.assertRaises(ValueError):
                read(*inputs)

    def test_bounded_guest_failure_detail(self):
        rows = [
            'FAIL: Browser query case-events status 502 after 12 ms',
            'FAIL: Browser query config-versions status unavailable after 3421 ms',
            'Guest API event request_slow classification other sqlstate other count 3',
            'Guest API event sql_failure classification lock sqlstate 55P03 count 1',
            'Guest portal containers 1 ready 0 restarts 0 last OOM 0',
            'Guest DB connections, blocked, idle transaction, rollbacks, deadlocks|5|0|0|86|0',
            'Guest api warning FailedCreatePodSandBox probe other count 1',
            'Guest portal sandbox deadline count 2',
            'Guest api pending startup count 1',
        ]
        for row in rows:
            self.assertEqual(lab_record.safe_line(row), row)
            self.assertIsNone(lab_record.safe_line(row + " private"))
        for row in [rows[0].replace('case-events','cases/88112/events'),
                    rows[1].replace('unavailable','999'),rows[2].replace('request_slow','private'),
                    rows[2].replace('other','secret'),rows[3].replace('55P03','TOKEN'),
                    rows[4].replace('portal','secret'),rows[5].replace('86','5'*40),
                    rows[6].replace('other','private'),rows[7].replace('deadline','private'),
                    rows[8].replace('startup','private'),rows[8].replace('1','10000000')]:
            self.assertIsNone(lab_record.safe_line(row))

    def test_rollout_failure_details_disqualify_an_otherwise_complete_run(self):
        events=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        for detail in ("Guest api sandbox deadline count 2",
                       "Guest api warning FailedCreatePodSandBox probe other count 1",
                       "Guest portal pending startup count 1"):
            with self.assertRaises(ValueError):
                lab_record.measured([*events,detail],"test-lab-reboot","compact","1.0.0-lab.12",None)

    def test_monotonic_stage_timings_are_ordered_and_bounded(self):
        historical=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        def marker(stage,ms):
            return f'Guest stage {stage} completed in {ms} ms'
        events=[]
        anchors=[(lab_record.PHASES[-1],"install",539211),
                 (next(x for x in historical if x.startswith('ACTIVE ')),"activate",344733),
                 (next(x for x in historical if x.startswith('{"revisions":')),"browser",132641),
                 (lab_record.CONNECTION,"verification",51219),(lab_record.LEDGER,"reinstall",103245),
                 (lab_record.PRESSURE,"pressure",31834)]
        for line in historical:
            if line.startswith('reserved epoch '):
                events.append(marker('reboot',367000))
            events.append(line)
            if anchors and anchors[0][0]==line:
                _,stage,ms=anchors.pop(0)
                events.append(marker(stage,ms))
        self.assertFalse(anchors)
        self.assertEqual(lab_record.safe_line(marker('activate',1)),marker('activate',1))
        for stage,ms in [('private',1),('QA_FOO',1234),('browser',0),('pressure',-1),('install',10**10)]:
            self.assertIsNone(lab_record.safe_line(marker(stage,ms)))
        def parse(rows):
            return lab_record.measured(rows,'test-lab-reboot','compact','1.0.0-lab.12',None)
        metrics=parse(events)
        self.assertEqual(metrics['stage_ms']['activate'],344733)
        self.assertEqual(metrics['stage_ms']['reboot'],367000)
        incomplete=[e for e in events if not e.startswith('Guest stage browser ')]
        for rows in (incomplete, [marker('browser',132641)]+incomplete, events+[marker('install',5)]):
            with self.assertRaises(ValueError):parse(rows)
        total=sum(metrics['stage_ms'].values())
        record=dict(schema='guest-2',environment='isolated-guest',status='PASS',command='make test-lab-reboot',
                    profile='compact',version='1.0.0-lab.12',previous=None,started_at='2026-12-27T20:00:00+00:00',
                    exit_code=0,elapsed_ms=total+30000,harness_sha256='a'*64,release_sha256='b'*64,
                    prior_sha256=None,transcript_sha256='c'*64,events=events,observed=metrics)
        lab_record.validate(record)
        configured=events[:1]+['Guest TCG 4 vCPU 8448 MiB host memory anonymous']+events[1:]
        current=record|dict(schema='guest-3',events=configured,observed=parse(configured))
        lab_record.validate(current)
        with self.assertRaises(ValueError):lab_record.validate(record|dict(schema='guest-3'))
        with self.assertRaises(ValueError):lab_record.validate(current|dict(schema='guest-2'))
        with self.assertRaises(ValueError):lab_record.validate(record|dict(elapsed_ms=total-1))
        with self.assertRaises(ValueError):lab_record.validate(record|dict(events=historical,observed=parse(historical)))
        lab_record.validate(record|dict(schema='guest-1',events=historical,observed=parse(historical)))

    def test_measured_schema_matches_both_release_directories(self):
        with TemporaryDirectory() as tmp:
            old,new=(Path(tmp)/tag for tag in ('old','new'))
            for folder in (old,new):
                (folder/'db/migrations').mkdir(parents=True)
                (folder/'db/migrations/001_initial.sql').write_text('select 1;\n')
            same=dict(unchanged_migrations=1)
            lab_record.verify_migrations('test-lab-upgrade',same,old,new)
            with self.assertRaises(ValueError):
                lab_record.verify_migrations('test-lab-upgrade',dict(unchanged_migrations=2),old,new)
            (new/'db/migrations/002_extra.sql').write_text('select 2;\n')
            with self.assertRaises(ValueError):
                lab_record.verify_migrations('test-lab-upgrade',same,old,new)
            forward=dict(schema_before=1,schema_after=2)
            lab_record.verify_migrations('test-lab-migrate',forward,old,new)
            with self.assertRaises(ValueError):
                lab_record.verify_migrations('test-lab-migrate',forward|dict(schema_after=3),old,new)
            (new/'db/migrations/001_initial.sql').write_text('select 3;\n')
            with self.assertRaises(ValueError):
                lab_record.verify_migrations('test-lab-migrate',forward,old,new)

    def test_each_upgrade_leg_needs_its_own_schema_and_reader_checks(self):
        source='1.0.0-lab.12'
        target='1.0.0-lab.13'
        history=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        start=history[:history.index(lab_record.LEDGER)+1]
        state=next(s for s in history if s.startswith('runtime '+source+' active '))
        schema='Verified unchanged migration ledger 12'
        read='HTTPS independent REVIEWER and RECIPIENT read one PENDING replay and two receipts '+'a'*64
        def step(change,v1,v2):
            return f'PASS QA_{change} {v1} to {v2}. Ledger, delivery, identities and credentials unchanged. '+'b'*64
        after=state.replace(source,target)
        cycle=f'PASS TEST release cycle {source} {target} {source} {target} '+lab_record.DRAIN
        events=[schema,step('UPGRADE',source,target),after,step('OPEN_NEXT',target,target),read,
                schema,step('ROLLBACK',target,source),state,step('BACK',source,source),read,
                schema,step('REAPPLY',source,target),after,step('RETURN',target,target),read,
                after,step('CUTOVER',target,target),read,cycle]
        def measure(rows):
            return lab_record.measured(start+rows+[lab_record.FINAL],'test-lab-upgrade','compact',target,source)
        # Four reads in one phase cannot attest to work present after every switch.
        baseline=[e for e in events if e!=schema]
        with self.assertRaises(ValueError):
            measure([read]*4+[e for e in baseline if e!=read])
        self.assertEqual(measure(events)['unchanged_migrations'],12)
        # The browser login count is independent of the number of controllers.
        start.extend(['Browser logins 12, first 410 ms, slowest 810 ms',
                      'Browser submissions 12, first 395 ms, slowest 795 ms'])
        verified=measure(events)
        self.assertEqual(verified['controllers'],6)
        self.assertEqual(verified['authentication']['sessions'],12)
        self.assertTrue(lab_record.safe_line(schema))
        for bad in (events[1:],events[:5]+[schema[:-1]+'3']+events[6:],
                    [s.replace('6 controllers','12 controllers') if s==after else s for s in events],
                    events[:7]+[after]+events[8:],events[:14]+[read,read]+events[15:17]+events[18:],
                    [read]*4+[e for e in events if e!=read],events[:12]+events[13:]):
            with self.assertRaises(ValueError):
                measure(bad)

    def test_timed_browser_does_not_change_forward_controller_count(self):
        source='1.0.0-lab.12'
        target='1.0.0-lab.15'
        history=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        start=history[:history.index(lab_record.LEDGER)+1]
        state=next(s for s in history if s.startswith('runtime '+source+' active ')).replace(source,target)
        observed=state.replace(' active ',' observe ')
        read='HTTPS independent REVIEWER and RECIPIENT read one PENDING replay and two receipts '+'a'*64
        ledger='. Ledger, delivery, identities and credentials unchanged. '+'b'*64
        end=(f'PASS forward-only TEST migration {source} {target} published cases, roles, '
             'encrypted enrollment, password rotation, revocation and receipts verified')
        timings=['Browser logins 12, first 410 ms, slowest 810 ms',
                 'Browser submissions 12, first 395 ms, slowest 795 ms']
        lines=start+timings+[read,'Verified migration prefix 12 through 15 and backfilled history',
                            f'PASS QA_FORWARD {source} to {target}'+ledger,state,
                            f'PASS QA_MIGRATED {target} to {target}'+ledger,read,lab_record.REVOKED,
                            lab_record.ACCOUNT,read,observed,lab_record.CONNECTION,end,lab_record.FINAL]
        def parse(rows):
            return lab_record.measured(rows,'test-lab-migrate','compact',target,source)
        record=parse(lines)
        self.assertEqual(record['controllers'],6)
        self.assertEqual(record['authentication']['sessions'],12)
        for bad in ([s for s in lines if s!=state], [s for s in lines if s!=observed],
                    [s.replace('6 controllers','12 controllers') if s==observed else s for s in lines],
                    [s.replace('submissions 12','submissions 6') for s in lines]):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_upgrade_browser_visits_prior_version_not_cold_target(self):
        self.assertNotIn('A18',lab_record.ACTIONS['test-lab-upgrade'])
        self.assertEqual(set(lab_record.ACTIONS['test-lab-upgrade']),{'A19','A25'})
        for action in ('test-lab','test-lab-reboot','test-lab-rebuild'):
            self.assertIn('A18',lab_record.ACTIONS[action])

    def test_handover_check_matches_exact_release_and_occurs_after_reinstall(self):
        from tempfile import TemporaryDirectory
        event="Guest handover checked 27 files 1.0.0-lab.12 "+"a"*64
        events=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        self.assertEqual(lab_record.safe_line(event),event)
        self.assertIsNone(lab_record.safe_line(event+" unreviewed text"))
        self.assertIsNone(lab_record.safe_line(event.replace("27 files","26 files")))
        place=events.index(lab_record.FINAL)
        def parse(extra):
            return lab_record.measured(events[:place]+extra+events[place:],
                                       'test-lab-reboot','compact','1.0.0-lab.12',None)
        data=parse([event])
        self.assertEqual(data['handover_inventory'],dict(files=27,release_sha256='a'*64))
        for rows in [[event,event],[event.replace('lab.12','lab.13')]]:
            with self.assertRaises(ValueError):
                parse(rows)
        with self.assertRaises(ValueError):
            lab_record.measured([event]+events,'test-lab-reboot','compact','1.0.0-lab.12',None)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'ops.mk').write_text('handover-info:\n')
            sample=dict(observed=data,release_sha256='a'*64)
            lab_record.portal_observations(sample,root)
            for bad in (dict(observed=parse([])),dict(release_sha256='b'*64)):
                with self.assertRaises(ValueError):
                    lab_record.portal_observations(sample|bad,root)

    def test_do_not_archive_unbounded_log_bodies(self):
        self.assertIsNone(lab_record.safe_line('login secret: do not store'))
        self.assertIsNone(lab_record.safe_line('Verified absent /etc/recon/instance ?cookie=private'))
        self.assertIsNone(lab_record.safe_line('{"revisions": 2,"users":["do not store"]}'))
        record = dict(revisions=2,receipts=2,first='DIFF',second='MATCHED',audited_views=12,
                      privacy=dict(gateway_json=160,cookie_checks=22,report_parts=8,password='private'),
                      stale_approval_guarded=True,resumed=False,browser='150.0.101.21',users=['private'])
        line = lab_record.safe_line(json.dumps(record))
        self.assertIsNotNone(line)
        self.assertNotIn('private',line)
        self.assertEqual(lab_record.safe_line(line),line)
        record["privacy"]["receipt_reloads"]=2
        item=lab_record.safe_line(json.dumps(record))
        self.assertEqual(json.loads(item)["privacy"]["receipt_reloads"],2)
        self.assertEqual(lab_record.safe_line(item),item)
        for incomplete in [None,False,1,2.0,3]:
            record["privacy"]["receipt_reloads"]=incomplete
            self.assertIsNone(lab_record.safe_line(json.dumps(record)))

    def test_portal_probe_is_strict_and_repeated(self):
        event="portal JSP, six tabs and 5 WAR assets verified. Home 100.5 ms, total 244.1 ms"
        self.assertEqual(lab_record.safe_line(event),event)
        self.assertIsNone(lab_record.safe_line(event+" one more field"))
        self.assertIsNone(lab_record.safe_line(event.replace("5 WAR","4 WAR")))
        lines=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        def parse(events):
            return lab_record.measured(events,'test-lab-reboot','compact','1.0.0-lab.12',None)
        data=parse(lines+[event,event.replace("100.5","111.7")])
        self.assertEqual(data["portal_probes"],2)
        self.assertEqual(data["max_home_ms"],111.7)
        for extra in [[event],[event,event.replace("244.1","4.8")],[event,event.replace("100.5","0.0")]]:
            with self.assertRaises(ValueError):
                parse(lines+extra)

    def test_log_rotation_witness_and_package_binding(self):
        from tempfile import TemporaryDirectory
        lines=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        statement='Guest entry rotation verified. Enforcing, httpd_log_t, mode 0600, 3 TLS probes accounted for'
        def parse(events):
            return lab_record.measured(events,'test-lab-reboot','compact','1.0.0-lab.12',None)
        expected={'enforcing':True,'log_type':'httpd_log_t','mode':'0600','probes':3}
        self.assertEqual(lab_record.safe_line(statement),statement)
        with TemporaryDirectory() as d:
            pkg=Path(d)
            unit=pkg/'deploy/systemd/recon-logrotate.timer'
            unit.parent.mkdir(parents=True)
            lab_record.portal_observations(dict(observed=parse(lines)),pkg)
            unit.touch()
            with self.assertRaises(ValueError):
                lab_record.portal_observations(dict(observed=parse(lines)),pkg)
            where=lines.index(lab_record.FINAL)
            valid=lines[:where]+[statement]+lines[where:]
            record=parse(valid)
            lab_record.portal_observations(dict(observed=record),pkg)
            self.assertEqual(record['entry_rotation'],expected)
            for bad in (statement+' raw',statement.replace('0600','0644'),statement.replace('3 TLS','1 TLS')):
                with self.assertRaises(ValueError):
                    parse(lines[:where]+[bad]+lines[where:])
            for wrong in ([statement]+lines,lines+[statement],valid+[statement]):
                with self.assertRaises(ValueError):
                    parse(wrong)

    def test_first_login_timings_include_full_browser_and_do_not_drop_failed_probes(self):
        entry='portal anonymous session and identity denial verified. Init 17.5 ms, denial 88.4 ms'
        login='Browser logins 12, first 450 ms, slowest 982 ms'
        events=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        where=next(i for i,line in enumerate(events) if line.startswith('{"revisions":'))
        count=json.loads(events[where])['privacy']['cookie_checks']
        login=login.replace('logins 12','logins '+str(count))
        def parse(seq):
            return lab_record.measured(events[:where]+seq+events[where:],
                                       'test-lab-reboot','compact','1.0.0-lab.12',None)
        out=parse([entry,login,entry])
        self.assertEqual(out['authentication']['sessions'],count)
        self.assertEqual(out['authentication']['slowest_ms'],982)
        self.assertEqual(out['gateway']['max_identity_denial_ms'],88.4)
        submit=f'Browser submissions {count}, first 370 ms, slowest 722 ms'
        self.assertEqual(lab_record.safe_line(submit),submit)
        measured=parse([login,submit])['authentication']
        self.assertEqual((measured['first_submit_ms'],measured['slowest_submit_ms']),(370,722))
        for invalid in ([entry+' extra'],[entry.replace('17.5','0.0')],
                        [login.replace('982','15')],[login,login],
                        [submit],[login,submit,submit],[login,submit.replace('722','983')],
                        [login,submit.replace('370','451')],[login,submit.replace('370','0')],
                        [login.replace('logins '+str(count),'logins 1')]):
            with self.assertRaises(ValueError):
                parse(invalid)
        self.assertIsNone(lab_record.safe_line('Browser login 4 failed user=private'))
        self.assertIsNone(lab_record.safe_line('Guest method, entry and upstream status, elapsed and upstream seconds GET 200 200 0.120 0.109 private'))
        self.assertIsNotNone(lab_record.safe_line('Guest method, entry and upstream status, elapsed and upstream seconds GET 200 200 0.120 0.109'))

    def test_failure_timings_cannot_appear_in_a_passing_record(self):
        lines=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        events=['FAIL: Browser login 2 failed at workspace, TimeoutError after 21340 ms. '
                'Response timings csrf 204 at 1 ms, me 401 at 202 ms, sessions 504 at 20501 ms',
                'FAIL: Browser query files status 502 after 49 ms',
                'Guest API event request_slow classification other sqlstate other count 2',
                'Guest portal containers 1 ready 0 restarts 0 last OOM 0',
                'Guest DB connections, blocked, idle transaction, rollbacks, deadlocks|5|0|0|86|0',
                'Guest login, denial, configuration, reports, receipts|2|1|0|0|0',
                'Guest method, entry and upstream status, elapsed and upstream seconds GET 401 401 0.120 0.109']
        for event in events:
            self.assertEqual(lab_record.safe_line(event),event)
            self.assertIsNone(lab_record.safe_line(event+" sensitive"))
            with self.assertRaises(ValueError):
                lab_record.measured(lines+[event],'test-lab-reboot','compact','1.0.0-lab.12',None)

    def test_no_success_without_business_and_terminal_evidence(self):
        for action in lab_record.ACTIONS:
            with self.assertRaises(ValueError):
                lab_record.measured(['Only loopback, no external route','PASS isolated TEST only. Cold install, browser, privacy, network policy and reinstall.'],
                                    action,'compact','1.0.0-lab.13',None)
        with self.assertRaises(ValueError):
            lab_record.phases(['ready','stale'],['stale','ready'])

    def test_real_interrupted_workflow(self):
        path=Path(__file__).parents[1]/'fixtures/lab/reboot.txt'
        lines=path.read_text().splitlines()

        def replay(events):
            return lab_record.measured(events,'test-lab-reboot','compact','1.0.0-lab.12',None)
        evidence=replay(lines)
        self.assertEqual(evidence['interrupted_rows'],2000)
        self.assertEqual(evidence['catchup_seconds'],349.75)
        self.assertEqual(evidence['work_available_percent'],[98.847,13,98.847])
        for fragment in ['LEASE_LOST','2026-12-20|SUCCEEDED','Catch-up','initial epoch','portal reached',
                         'abrupt stop','ACTIVE lab_check','2026-12-19 per','containerd','2|SUCCEEDED|MATCHED']:
            changed=[line for line in lines if fragment not in line]
            with self.subTest(missing=fragment),self.assertRaises(ValueError):
                replay(changed)
        for before,after in [('349.75','900.01'),('349.75','40.0'),('pct 13.0','pct 19.0'),
                             ('|2000|0','|30000|0'),('30000 different 30000','30000 different 1000'),
                             ('reserved epoch 1798385266','reserved epoch 1797385266')]:
            changed=[line.replace(before,after) for line in lines]
            with self.subTest(tampered=before), self.assertRaises(ValueError):
                replay(changed)
        with self.assertRaises(ValueError):
            replay(lines+[next(line for line in lines if 'Catch-up' in line)])
        with self.assertRaises(ValueError):
            lab_record.measured(lines,'test-lab-reboot','standard','1.0.0-lab.12',None)

    def test_early_release_cannot_replace_current_privacy_checks(self):
        lines=(Path(__file__).parents[1]/'fixtures/lab/reboot.txt').read_text().splitlines()
        where=next(i for i,row in enumerate(lines) if row.startswith('{"revisions"'))
        older=json.loads(lines[where])
        del older['privacy']
        lines[where]=lab_record.safe_line(json.dumps(older))
        self.assertNotIn('privacy',json.loads(lines[where]))
        self.assertIsNone(lab_record.safe_line(json.dumps(older|{'users':['private']})))
        for command in ['test-lab','test-lab-reboot']:
            with self.assertRaisesRegex(ValueError,'privacy counts'):
                lab_record.measured(lines,command,'compact','1.0.0-lab.12',None)
        self.assertFalse(lab_record.ACTIONS['test-lab-migrate'])


class GuestBackupMarkers(unittest.TestCase):
    def test_recovery_markers_follow_matching_activations(self):
        events=(Path(__file__).parents[1]/"fixtures/lab/reboot.txt").read_text().splitlines()
        source="1.0.0-lab.12"
        i=next(i for i,x in enumerate(events) if x.startswith('{"revisions":'))
        j=events.index("Business read/write reactivated 303.46 s")
        first="Guest approved backup QA_ACTIVATE "+source+" WAL epoch 1798382000 registered 1798382092"
        resumed="Guest approved backup QA_RESUME "+source+" WAL epoch 1798383010 registered 1798383100"
        def parse(a,b):
            return lab_record.measured(events[:i]+[a]+events[i:j]+[b]+events[j:],
                                       'test-lab-reboot','compact',source,None)
        self.assertEqual(lab_record.safe_line(first),first)
        proof=parse(first,resumed)["backup_markers"]
        self.assertEqual([item["registration_lag_seconds"] for item in proof],[92,90])
        self.assertIsNone(lab_record.safe_line(first+" confidential"))
        for wrong in (resumed,first.replace("1798382092","1798381000"),
                      first.replace(source,"1.0.0-new"),first.replace("QA_ACTIVATE","QA_REPLACEMENT")):
            with self.assertRaises(ValueError):
                parse(wrong,resumed)

    def test_require_marker_and_login_for_corresponding_shipments(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            package=Path(folder)
            sql=package/"deploy/backup/register.sql"
            sql.parent.mkdir(parents=True)
            sql.touch()
            approval=dict(command="make test-lab",observed={"portal_probes":3})
            with self.assertRaisesRegex(ValueError,"backup"):
                lab_record.portal_observations(approval,package)
            approval["observed"]["backup_markers"]=[{"registration_lag_seconds":45}]
            with self.assertRaisesRegex(ValueError,"gateway"):
                lab_record.portal_observations(approval,package)
            approval["observed"]["gateway"]={"samples":2}
            with self.assertRaisesRegex(ValueError,"login"):
                lab_record.portal_observations(approval,package)
            approval["observed"]["authentication"]={"sessions":12}
            lab_record.portal_observations(approval,package)
            del approval["observed"]["authentication"]
            approval["command"]="make test-lab-migrate"
            lab_record.portal_observations(approval,package)

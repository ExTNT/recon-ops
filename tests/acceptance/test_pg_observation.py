"""The database assertion marker alone cannot qualify newly acquired checks."""
import json
import unittest

from ops import acceptance_pg


class DatabaseObservations(unittest.TestCase):
    def setUp(self):
        self.ok = dict(stale_token=1, current_token=2, stale_progress=0,
                       stale_candidates=0, candidates=1, separate_backends=True)
        self.line = "    workflow_test.go:291: OBSERVED A08 " + json.dumps(self.ok) + "\n"

    def test_only_one_case_bound_measurement(self):
        self.assertEqual(acceptance_pg.capture("A08", self.line), self.ok)
        for text in ("", self.line * 2, self.line.replace("A08", "A07"),
                     self.line.replace("workflow_test.go", "caller.py"),
                     self.line.replace('{"stale_token":','{"candidates":0,"stale_token":')):
            with self.subTest(text=text),self.assertRaises(ValueError):
                acceptance_pg.capture("A08",text)

    def test_reject_wrong_values_types_and_extra_fields(self):
        for key,value in (("current_token",1),("stale_candidates",1),("separate_backends",1),
                          ("stale_progress",True),("candidates",1.0),("secret","private")):
            with self.subTest(field=key),self.assertRaises(ValueError):
                acceptance_pg.check("A08",self.ok|{key:value})
        with self.assertRaises(ValueError):
            acceptance_pg.check("A08",{})

    def test_report_and_origin_are_not_interchangeable(self):
        origins=dict(versions=2,first_sha256="a"*64,second_sha256="b"*64)
        acceptance_pg.check("A05",origins)
        for bad in (dict(versions=1),dict(first_sha256="not a digest"),dict(second_sha256="a"*64)):
            with self.assertRaises(ValueError):
                acceptance_pg.check("A05",origins | bad)

    def test_known_database_cases_have_observation_rules(self):
        from ops import acceptance
        expected={name for name,row in acceptance.cases().items() if row['environment']=='postgres'}
        self.assertEqual(set(acceptance_pg.EXPECTED),expected)

    def test_capacity_samples_both_limits_and_requires_recovery(self):
        pre=dict(cli_exit=3,cli_retries=2,capacity_alerts=1,failed_attempts=1,
                 successful_attempts=1,source_manifests=3,initial_bytes=4096*2022,
                 initial_inodes=452,restored_bytes=4096*2022,restored_inodes=452,
                 full_us=1600,restored_us=22000)
        a=pre|dict(kernel_limit="bytes",remaining_bytes=0,remaining_inodes=450)
        b=pre|dict(kernel_limit="inodes",remaining_bytes=4096*2022,remaining_inodes=0)
        def log(row):
            return "    workflow_test.go:660: KERNEL_FAULT A21 "+json.dumps(row)+"\n"
        self.assertEqual(acceptance_pg.capture_capacity(log(a)+log(b)),dict(bytes=a,inodes=b))
        for text in (log(a), log(b)+log(a), log(a)*2,log(a)+log(b)*2,log(a)+log(b).replace("A21","A12")):
            with self.subTest(text=text),self.assertRaises(ValueError):
                acceptance_pg.capture_capacity(text)
        for bad in (dict(capacity_alerts=0),dict(full_us=22000),dict(restored_inodes=0),
                    dict(remaining_bytes=1),dict(remaining_inodes=0),dict(cli_exit=0),
                    dict(cli_retries=True),dict(source_manifests=2),dict(successful_attempts=0),
                    dict(restored_bytes=0),dict(secret="private")):
            with self.subTest(fields=bad),self.assertRaises(ValueError):
                acceptance_pg.check_capacity(dict(bytes=a|bad,inodes=b))

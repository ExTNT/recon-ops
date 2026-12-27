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

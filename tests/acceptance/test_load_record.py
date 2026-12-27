"""Recompute the five-round projection from previously measured, public TEST counters."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from ops import load_record


class LoadRecord(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parents[1]/'bench/service-20261227T140501Z.ndjson'
        runs = [json.loads(line) for line in path.read_text().splitlines()]
        self.rounds = [load_record.project(r) for r in runs]

    def test_top_three_and_min_rate(self):
        observed = load_record.replay(self.rounds)
        peaks = self.rounds[1:4]
        self.assertEqual(observed['peak_runs'],3)
        self.assertEqual(observed['slowest_candidate_seconds'],max(r['end_to_end_seconds'] for r in peaks))
        self.assertEqual(observed['minimum_rate'],min(r['rows_per_second'] for r in peaks))
        self.assertNotIn('query_id', json.dumps(self.rounds))
        self.assertNotIn('scope_id', json.dumps(self.rounds))
        slower=deepcopy(self.rounds)
        slower[2]['end_to_end_seconds']=901
        self.assertEqual(load_record.replay(slower)['failed_days'],[slower[2]['day']])

    def test_reject_missing_resources_labels_and_counts(self):
        for field,value in [('sort_peak_bytes',0), ('rss_bytes',True), ('conserved',False),
                            ('day',self.rounds[-1]['day']), ('rows_per_second',123),
                            ('security_controls_verified',0),('different',0),('user','blocked')]:
            bad=deepcopy(self.rounds)
            bad[1][field]=value
            with self.subTest(field=field), self.assertRaises(ValueError):
                load_record.replay(bad)
        with self.assertRaises(ValueError):
            load_record.replay(self.rounds[:-1])

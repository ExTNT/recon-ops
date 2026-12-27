"""Reject self-consistent file hashes for semantically inconsistent A09–A11."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from ops import acceptance, acceptance_core as core


class CoreRecord(unittest.TestCase):
    def sample(self,case):
        root=Path(self.tmp.name)/case
        root.mkdir()
        self.root=root
        self.row=acceptance.cases()[case]
        self.item=dict(case_id=case,task_ids=self.row["task_ids"],environment="local",command="make test-core",
                       status="PASS",exit_code=0,started_at="2026-12-27T00:00:01Z",source_digest="0"*64,
                       observation_schema=core.SCHEMA,observed=core.expected_observation(case))
        self.files={"inputs.json":core.expected_inputs(case),
                    "tests.log":f"--- PASS: {core.RUNS[case]} (0.03s)\n"}
        if case=="A10":
            self.item["build_digest"]="2"*64
            self.files["cli.json"]={"args":core.CLI_ARGS[:],"exit_codes":{"offset":0,"bad-scope":2,"scratch-limit":3}}
        self.verify()
        return self.item["observed"]

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def verify(self):
        item=deepcopy(self.item)
        item["evidence"]=[]
        for name,value in ({"observed.json":item["observed"]}|self.files).items():
            file=self.root/name
            file.write_text(value if isinstance(value,str) else acceptance.dump(value))
            item["evidence"].append(dict(file=name,sha256=acceptance.digest(file)))
        path=self.root/"result.json"
        path.write_text(acceptance.dump(item))
        return acceptance.checked(self.row,path)

    def reject(self,container,key,bad):
        good=container[key]
        try:
            for value in bad:
                with self.subTest(field=key,value=value),self.assertRaises(ValueError):
                    container[key]=value
                    self.verify()
        finally:
            container[key]=good

    def test_reorder(self):
        data=self.sample("A09")
        self.reject(data,"content_digests",[["a"*64]*2, data["content_digests"][:1]])
        self.reject(data["runs"][1],"different",[1,False])
        self.reject(data["runs"][1],"matched",[1,2.0])
        self.reject(self.files["inputs.json"],"reordered",[self.files["inputs.json"]["ordered"]])
        self.reject(self.files,"inputs.json",[core.fixed("offset")])
        self.assertEqual(core.measurements("A09",data)["runs"],2)

    def test_offset(self):
        data=self.sample("A10")
        self.reject(data["differences"][1]["a"],"line",[2,"3",3.0])
        self.reject(data["differences"][0],"delta_minor",["1000",1000])
        self.reject(self.files["cli.json"]["exit_codes"],"offset",[False,2])
        self.reject(self.files["cli.json"],"args",[core.CLI_ARGS[:-1]])
        self.reject(self.item,"build_digest",[None,"bad"])
        self.reject(self.item,"exit_code",[False,1])
        self.reject(self.item,"source_digest",["",None])
        self.reject(self.item,"observation_schema",[None,"local-0"])
        self.reject(self.files,"tests.log",["--- PASS: TestOffsetOther (0.00s)\n",self.files["tests.log"]*2])
        self.files.pop("cli.json")
        with self.assertRaises(ValueError):
            self.verify()

    def test_groups(self):
        data=self.sample("A11")
        self.reject(data["summary"],"only_a",[True,0,1.0])
        self.reject(data["summary"],"conserved",[1,False])
        self.reject(data,"summary",[data["summary"]|{"total_a_minor":"375"}])
        self.reject(data["controls"][1],"diff_b",["0",1])
        self.reject(data["controls"][2],"unit",["MINOR"])
        self.reject(data,"controls",[data["controls"][:3],data["controls"][::-1]])
        self.reject(self.files["inputs.json"]["multicurrency"],"B/trades-001.csv",["0"*64])
        self.reject(self.files,"inputs.json",['{"x":0,"x":1}'])
        self.files.pop("inputs.json")
        with self.assertRaises(ValueError):
            self.verify()

    def test_legacy_requires_original_shape(self):
        for case in core.RUNS:
            self.sample(case)
            del self.item["observation_schema"]
            with self.assertRaises(ValueError):
                self.verify()
            self.files["inputs.json"]=core.fixed("offset")
            result=self.verify()
            self.assertNotIn("measurements",acceptance.summary(self.row,result,"old"))

    def test_unique_markers(self):
        for case in core.RUNS:
            data=self.sample(case)
            actual=self.files["inputs.json"]
            first=f"    core_test.go:71: INPUTS {case} {json.dumps(actual)}\n"
            last=f"    core_test.go:81: OBSERVED {case} {json.dumps(data)}\n"
            self.assertEqual(core.capture(case,first+last),(data,actual))
            for text in (first,last,first*2+last,first+last*2,first+last.replace("{",'{"runs":1,"runs":2,',1)):
                with self.assertRaises(ValueError):
                    core.capture(case,text)

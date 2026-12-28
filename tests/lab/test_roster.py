"""Run the guest's stage-specific roster checks against real migration SQL."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


LAB = Path(__file__).resolve().parent
TOP = LAB.parents[1]


class GuestRosterTest(unittest.TestCase):
    def predicate(self, stage, marker=""):
        result = subprocess.run(
            ["bash", "-eu", "-c", 'source ./roster.sh; guest_roster_sql "$1" "$2"',
             "roster", stage, marker], cwd=LAB, text=True, capture_output=True, check=True)
        return result.stdout.strip() + ";"

    def test_actual_guest_hooks(self):
        guest = (LAB / "guest.sh").read_text()
        start = guest.index("source /root/lab-input/roster.sh")
        end = guest.index("fixture(){", start)
        self.assertIn('guest_roster_sql "$stage" "${5:-}"', guest[start:end])
        self.assertIn('$(sql_admin "$roster") == t', guest[start:end])
        self.assertNotIn("count(*) from principal') == 8", guest)
        self.assertIn("QA_FORWARD/complete", guest[:start])
        self.assertIn("QA_MIGRATED/stages", guest[:start])
        with self.assertRaises(subprocess.CalledProcessError):
            self.predicate("verify", "unrelated")

    def test_forward_enrollment_and_revocation(self):
        files = sorted((TOP / "db/migrations").glob("*.sql"))
        sql = ["CREATE ROLE recon_app; CREATE ROLE recon_read; CREATE ROLE recon_backup;"
               " CREATE TABLE schema_migration(version int, checksum text);"]
        expected = []

        def check(stage, value, marker=""):
            sql.append(self.predicate(stage, marker))
            expected.append("t" if value else "f")

        def revoked(value):
            check("revoked", value)
            for stage in ("verify", "rotation", "handover", "shutdown"):
                check(stage, value, "after-revocation")

        # The first half runs against the 012 schema, before provision_mode.
        sql.extend(p.read_text() for p in files[:12])
        sql.append("""
            INSERT INTO scope(id,mode) VALUES ('TEST01','TEST');
            INSERT INTO principal(username,person,hash)
                SELECT 'e2e_'||r,'staff_'||r,'unused'
                  FROM unnest(array['ops','admin','reviewer','handler','source_a',
                                    'source_b','auditor','recipient']) AS r;
            INSERT INTO role_grant SELECT username,'TEST01',upper(substr(username,5)) FROM principal;
        """)
        check("activate", True)
        check("reinstall", True)
        sql.extend(p.read_text() for p in files[12:])
        check("enroll", True)
        check("rotate", False)
        sql.append("""
            INSERT INTO principal(username,person,hash,provision_mode)
              VALUES ('qa_newhire','qa_person','unused','TEST');
        """)
        check("enroll", False)
        check("rotate", False)
        sql.append("""
            INSERT INTO audit_event(scope_id,actor,request_id,action,detail)
              VALUES ('TEST01','system','first','ENROLL','{"username":"qa_newhire","mode":"TEST"}');
            INSERT INTO role_grant VALUES ('qa_newhire','TEST01','AUDITOR');
        """)
        check("rotate", False)
        sql.append("INSERT INTO session VALUES ('first','qa_newhire',now()+interval '1 hour',false);")
        check("rotate", True)
        check("revoked", False)
        sql.append("UPDATE role_grant SET role='OPS' WHERE username='qa_newhire';")
        check("rotate", False)
        sql.append("""
            UPDATE role_grant SET role='AUDITOR' WHERE username='qa_newhire';
            INSERT INTO audit_event(actor,request_id,action,detail)
              VALUES ('system','second','ROTATE','{"username":"qa_newhire"}');
        """)
        check("rotate", False)
        sql.append("UPDATE session SET revoked=true;")
        check("revoked", False)
        sql.append("""
            DELETE FROM role_grant WHERE username='qa_newhire';
            INSERT INTO session VALUES ('second','qa_newhire',now()+interval '1 hour',false);
        """)
        check("revoked", False)
        sql.append("UPDATE session SET revoked=true;")
        revoked(True)
        for stage in ("verify", "rotation", "handover", "shutdown"):
            check(stage, False)
        for mutation in (
            "UPDATE principal SET person='unrelated' WHERE username='qa_newhire'",
            "UPDATE principal SET provision_mode='SHADOW' WHERE username='qa_newhire'",
            "UPDATE principal SET enabled=false WHERE username='e2e_admin'",
            "UPDATE role_grant SET role='OPS' WHERE username='e2e_auditor'",
            "INSERT INTO scope(id,mode) VALUES ('TEST02','TEST')",
            "INSERT INTO principal(username,person,hash,provision_mode) VALUES ('extra','other','unused','TEST')",
        ):
            sql.append("BEGIN; " + mutation + ";")
            revoked(False)
            sql.append("ROLLBACK;")

        # No listener, not even a local Unix socket. The cluster is discarded.
        with tempfile.TemporaryDirectory(prefix="recon-lab-roster-") as data:
            subprocess.run(["initdb", "-D", data, "-U", "postgres", "-A", "trust",
                            "--no-locale", "-E", "UTF8"], capture_output=True, check=True)
            result = subprocess.run(
                ["postgres", "--single", "-j", "-D", data, "-c", "logging_collector=off", "postgres"],
                input="\n\n".join(x.strip() for x in sql) + "\n\n", text=True,
                capture_output=True, check=True, timeout=90)
        self.assertNotRegex(result.stderr, r"(?:ERROR|FATAL|PANIC):")
        self.assertEqual(re.findall(r'roster_ok = "([tf])"', result.stdout), expected)

"""Exercise the transfer boundary on disposable, non-executable data."""
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from ops import delivery as d


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.media = self.root / "transfer"
        self.media.mkdir()

    def archive(self, rows):
        dst = self.media / "bin.tar.gz"
        with tarfile.open(dst, "w:gz") as t:
            for name, kind in rows:
                f = tarfile.TarInfo(name)
                if kind == "file":
                    f.size = 4
                    t.addfile(f, BytesIO(b"abcd"))
                else:
                    f.type, f.linkname = kind, "../escape"
                    t.addfile(f)
        return dst

    def test_only_unique_regular_files_in_one_root(self):
        for path in ("bin/../extra", "/bin/x", "wrong/x", "bin//x", "bin/./x", "bin/x"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as temp:
                dst = self.archive([("bin/x","file"),(path,"file")])
                with self.assertRaises(ValueError):
                    d.unpack(dst, Path(temp), 100)
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                dst = self.archive([("bin/a",kind)])
                with self.assertRaises(ValueError):
                    d.unpack(dst, Path(temp), 100)
        self.assertFalse((self.root/"escape").exists())

    def test_limits_apply_to_total_unpacked_bytes(self):
        dst = self.archive([("bin/x","file"),("bin/y","file")])
        with self.assertRaises(ValueError):
            d.unpack(dst, self.root/"small", 7)
        root = d.unpack(dst, self.root/"normal", 8)
        self.assertEqual((root/"x").read_bytes(), b"abcd")

    def test_versions_and_allowlist(self):
        for v, prior in (("1.0.0","1.0.0"),("1.2.0","../v"),("/1.2.0","1.1.0")):
            with self.assertRaises(ValueError):
                d.names(v, prior, "recon-evidence-1.0.0-1234567890abcdef.tar.gz")
        for extra in ("raw.txt", "recon-evidence-1.1.0-1234567890abcdef.tar.gz"):
            with self.assertRaises(ValueError):
                d.names("1.2.0", "1.1.0", extra)
        files = d.names("1.2.0", "1.1.0", "recon-evidence-1.2.0-1234567890abcdef.tar.gz")
        self.assertIn("recon-ops-1.1.0-linux-amd64.tar.gz", files)
        self.assertIn("recon-components-1.2.0-linux-amd64.tar.gz", files)

    def test_rollback_requires_identical_sql(self):
        old, new = self.root/"prior", self.root/"today"
        for pkg in (old, new):
            path = pkg/"db/migrations"
            path.mkdir(parents=True)
            (path/"001.sql").write_text("select 1;")
        self.assertEqual(d.same_schema(old, new), 1)
        for name in ("001.sql", "002.sql"):
            (new/"db/migrations"/name).write_text("select 2;")
            with self.assertRaises(ValueError):
                d.same_schema(old, new)
            (new/"db/migrations/001.sql").write_text("select 1;")

    def test_bundle_rejects_untracked_files_mismatch_and_lost_exec(self):
        repo = self.root/"src"
        repo.mkdir()
        def git(*args):
            subprocess.run(["git","-C",repo,*args], check=True, stdout=subprocess.DEVNULL)
        git("init", "-q", "-b", "main")
        (repo/"a").write_bytes(b"wa")
        git("add", "a")
        git("-c","user.name=TEST","-c","user.email=test@example.invalid","commit","-qm","Initial")
        bundle = self.root/"history.bundle"
        git("bundle","create",str(bundle),"HEAD","refs/heads/main")
        comp = self.root/"components"
        comp.mkdir()
        (comp/"a").write_bytes(b"wa")
        tracked = {"a"}
        d.check_git(bundle, comp, tracked, self.root/"clone")
        for i in range(3):
            if i == 0:
                tracked.add("local.key")
            if i == 1:
                tracked.remove("local.key")
                (comp/"a").write_bytes(b"wb")
            if i == 2:
                (comp/"a").write_bytes(b"wa")
                (comp/"a").chmod(0o755)
            with self.assertRaises(ValueError):
                d.check_git(bundle, comp, tracked, self.root/("bad"+str(i)))

    def test_checksum_file_cannot_name_an_external_path(self):
        for rel in ("../db", "/etc/shadow", "unused"):
            (self.media/"SHA256SUMS").write_text("a"*64+"  "+rel+"\n")
            with self.assertRaises(ValueError):
                d.check_outer(self.media, {"db"})
        (self.media/"db").symlink_to(self.media/"SHA256SUMS")
        with self.assertRaises(ValueError):
            d.check_outer(self.media, {"db"})

    def test_directory_digest_is_canonical(self):
        name = self.media/"ok"
        name.write_text("ok")
        outer = self.media/"SHA256SUMS"
        outer.write_bytes(d.sums(self.media, {"ok"}))
        d.check_outer(self.media, {"ok"})
        for change in ("extra","corrupt","duplicate"):
            if change == "extra":
                (self.media/"raw").write_text("private")
            elif change == "corrupt":
                (self.media/"raw").unlink()
                name.write_text("different")
            else:
                name.write_text("ok")
                outer.write_bytes(outer.read_bytes()*2)
            with self.assertRaises(ValueError):
                d.check_outer(self.media, {"ok"})

import unittest

import run


class OfflineLabTest(unittest.TestCase):
    def setUp(self):
        self.table = (run.TOP/"deploy/storage/volumes.tsv").read_text()

    def test_volume_registry(self):
        volumes = run.volumes(self.table)
        self.assertEqual(len(volumes), 7)
        self.assertEqual(volumes[-1][:2], ("backup", "/mnt/recon-backup"))

    def test_reject_destructive_inputs(self):
        for change in (self.table.replace("inbox ", "/dev/sda ", 1),
                       self.table.replace("/srv/recon/work", "/"),
                       self.table.replace("RECON_WORK", "RECON_PGDATA"),
                       self.table.replace("10001", "0"),
                       self.table.replace("40Gi", "400Gi"),
                       self.table + self.table.splitlines()[0],
                       self.table.splitlines()[0]):
            with self.subTest(change=change[:30]):
                with self.assertRaises(SystemExit):
                    run.volumes(change)

    def test_no_guest_access_directly_to_host_devices(self):
        command = run.boot_args([])
        self.assertNotIn("vfio", " ".join(command))
        self.assertFalse(any("/dev/" in arg for arg in command))
        self.assertIn("user,id=lab,hostfwd=tcp:127.0.0.1:22440-:22", command)
        self.assertIn("StrictHostKeyChecking=yes", run.SSH)

    def test_reject_unsafe_inputs_before_image_check(self):
        for version, parent in [("0.1.0-../abc", run.TOP.parent),
                                ("0.1.0", run.TOP), ("0.1.0", run.TOP.parent)]:
            with self.assertRaises(SystemExit):
                run.check_files(version, run.Path("/dev/null"), run.TOP, parent)

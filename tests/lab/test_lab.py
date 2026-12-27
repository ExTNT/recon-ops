import unittest

import run


class OfflineLabTest(unittest.TestCase):
    def setUp(self):
        self.table = (run.TOP/"deploy/storage/volumes.tsv").read_text()

    def test_volume_registry(self):
        volumes = run.volumes(self.table)
        self.assertEqual(len(volumes), 7)
        self.assertEqual(volumes[-1][:2], ("backup", "/mnt/recon-backup"))

    def test_rotation_checks_the_only_test_scope_before_forcing_a_rollover(self):
        guest=(run.TOP/"tests/lab/guest.sh").read_text()
        rotation=guest.split("    rotation)\n",1)[1].split("    monitor)\n",1)[0]
        before=rotation.split("systemctl start recon-logrotate.service",1)[0]
        self.assertIn("$(getenforce) == Enforcing",before)
        self.assertNotIn("sql_read ",before)
        self.assertIn("$(sql_admin 'select id,mode from scope') == 'TEST01|TEST'",before)
        self.assertIn("--wait-for-state-lock",rotation)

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

    def test_reservation_only_on_the_empty_17_gib_work_volume(self):
        from pressure import reservation
        unit = 1 << 30
        self.assertEqual(reservation(17 * unit, 16 * unit, 4096),
                         (16 * unit - ((17 * unit * 13 // 100) // 4096) * 4096))
        for total, available in [(16, 15), (18, 17), (1, 1), (17, 19), (17, 14), (0, 0)]:
            with self.subTest(total=total, available=available), self.assertRaises(SystemExit):
                reservation(total * unit, available * unit, 4096)

    def test_local_pressure_is_refused(self):
        from pressure import require_guest
        with self.assertRaises(SystemExit):
            require_guest("invalid")

    def test_resources_follow_guest_profile(self):
        for profile,cpus,memory in [("compact","4","8448"),("standard","8","16384")]:
            command = run.boot_args([], profile)
            self.assertEqual(command[command.index("-smp")+1], cpus)
            self.assertEqual(command[command.index("-m")+1], memory)
            self.assertEqual("-object" in command, profile=="standard")
            self.assertFalse(any("/dev/" in arg for arg in command))
            if profile=="standard":
                backend=command[command.index("-object")+1]
                self.assertIn("mem-path=ram",backend)
                self.assertIn("share=on",backend)
                self.assertIn("size=16384M",backend)
        for profile in ("", "prod", "standard,mem-path=/dev/sda"):
            with self.assertRaises(SystemExit):
                run.boot_args([],profile)

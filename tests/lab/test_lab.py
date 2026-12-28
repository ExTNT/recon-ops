import unittest
import json

import run
import diagnostics
import pod_logs


class OfflineLabTest(unittest.TestCase):
    def test_only_wait_for_starting_scanner(self):
        row = (b'Error from server (BadRequest): container "scan" in pod "scan-29970010-w7p9x"'
               b' is waiting to start: ContainerCreating\n')
        self.assertEqual(pod_logs.starting_scan(row), "scan-29970010-w7p9x")
        self.assertEqual(pod_logs.starting_scan(row.replace(b"ContainerCreating", b"PodInitializing")),
                         "scan-29970010-w7p9x")
        for other in (row + row, b"warning\n" + row, row + b"private", row.replace(b"scan-", b"api-"),
                      row.replace(b"BadRequest", b"Forbidden"), row.replace(b"scan-", b"scan-/"),
                      row.replace(b"ContainerCreating", b"ImagePullBackOff"), row.replace(b'"scan"', b'"db"')):
            self.assertIsNone(pod_logs.starting_scan(other))

    def test_optional_anonymous_memory_keeps_standard_cpu_and_ram(self):
        plain = run.boot_args([], "standard", "anonymous")
        self.assertEqual(plain[plain.index("-m")+1], "16384")
        self.assertEqual(plain[plain.index("-smp")+1], "8")
        self.assertEqual(plain[plain.index("-machine")+1], "q35")
        self.assertNotIn("-object", plain)
        self.assertFalse(any("mem-path" in value for value in plain))
        self.assertEqual(run.boot_args([], "compact", "auto"),
                         run.boot_args([], "compact", "anonymous"))
        for value in ("", "file", "anonymous,mem-path=/etc", "anonymous\n", "/dev/zero"):
            with self.assertRaises(SystemExit):
                run.boot_args([], "standard", value)

    def test_bounded_failure_summary_uses_fixed_values_only(self):
        raw = b'{"msg":"sql_failure","sqlstate":"55P03","reason":"private"}\n' * 2
        raw += b'{"msg":"request_failed","failure":"timeout","sqlstate":"private"}\n'
        raw += b'{"msg":"private","sqlstate":"55P03"}\nNOT_JSON\n{"msg":[]}\n'
        self.assertEqual(diagnostics.summarize("api",raw),[
            "Guest API event request_failed classification timeout sqlstate other count 1",
            "Guest API event sql_failure classification other sqlstate 55P03 count 2"])
        state = dict(ready=True, restartCount=2,
                     lastState=dict(terminated=dict(reason="OOMKilled",message="private")))
        doc = dict(items=[dict(metadata=dict(labels=dict(app=app),name="private"),
                               status=dict(containerStatuses=[state])) for app in ("api","private")])
        self.assertEqual(diagnostics.summarize("pods",json.dumps(doc).encode()),
                         ["Guest api containers 1 ready 1 restarts 2 last OOM 1"])
        self.assertEqual(diagnostics.summarize("api",b"x"*(diagnostics.LIMIT+1)),
                         ["Guest diagnostics exceeded limit"])

    def test_rollout_warnings_keep_only_counts_components_and_probe_types(self):
        event = dict(type="Warning", reason="Unhealthy", count=2,
                     involvedObject={"kind":"Pod","name":"portal-545769f466-xf12w"},
                     message="Readiness probe failed: private address")
        raw = json.dumps(dict(items=[
            event, event | dict(count=1),
            event | dict(reason="FailedMount",message="some private path"),
            event | dict(message="Startup probe failed: private output"),
            event | dict(reason="not for export",message="private"),
            event | dict(involvedObject={"kind":"Pod","name":"private"}),
            event | dict(type="Normal"), event | dict(count=True)
        ])).encode()
        self.assertEqual(diagnostics.summarize("events",raw),[
            "Guest portal warning FailedMount probe other count 2",
            "Guest portal warning Unhealthy probe readiness count 3",
            "Guest portal warning Unhealthy probe startup count 2",
            "Guest portal warning other probe other count 2"])

    def test_sandbox_failure_reveals_categories_only(self):
        event = dict(type="Warning", reason="FailedCreatePodSandBox", count=1,
                     involvedObject={"kind":"Pod","name":"api-private"})
        details = ["Failed to setup network: private path", "private: context deadline exceeded",
                   "private: DeadlineExceeded", "private: permission denied",
                   "private: no space left on device", "private: image pull failed",
                   "private: no known phrase"]
        raw = json.dumps({"items":[event | dict(message=m) for m in details]}).encode()
        self.assertEqual(diagnostics.summarize("events",raw),[
            "Guest api warning FailedCreatePodSandBox probe other count 7",
            "Guest api sandbox deadline count 2",
            "Guest api sandbox image count 1",
            "Guest api sandbox network count 1",
            "Guest api sandbox other count 1",
            "Guest api sandbox permission count 1",
            "Guest api sandbox storage count 1"])

    def test_rollout_container_start_counts_no_names_or_messages(self):
        states = [dict(ready=False,started=False,state={"running":{"startedAt":"private"}}),
                  dict(ready=False,started=True,state={"running":{}}),
                  dict(ready=False,state={"waiting":{"reason":"private"}})]
        pod = dict(metadata={"labels":{"app":"portal"}},status={"containerStatuses":states})
        self.assertEqual(diagnostics.summarize("pods",json.dumps({"items":[pod]}).encode()),[
            "Guest portal containers 3 ready 0 restarts 0 last OOM 0",
            "Guest portal pending readiness count 1",
            "Guest portal pending startup count 1",
            "Guest portal pending waiting count 1"])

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
            command = run.boot_args([], profile, "auto")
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

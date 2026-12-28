"""Stream the private TEST log sample, including scan Pods still starting."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time


CLIENT = ("/usr/local/bin/k3s", "kubectl", "--kubeconfig=/etc/rancher/k3s/k3s.yaml", "-n", "recon")
SELECTOR = ("-l", "app in (worker,dispatch,scan,api,db,portal)")
STARTING = re.compile(
    rb'Error from server \(BadRequest\): container "scan" in pod "(scan-[0-9]{1,16}-[a-z0-9]{5})"'
    rb' is waiting to start: (?:ContainerCreating|PodInitializing)\n?'
)


def starting_scan(message):
    match = STARTING.fullmatch(message)
    return match[1].decode("ascii") if match else None


def collect(client, sink):
    """Never discard partial output. Before re-listing, read the named Pod too."""
    deadline = time.monotonic() + 120
    target = None
    for attempt in range(12):
        left = deadline - time.monotonic()
        if left < 1:
            break
        args = ["pod/" + target] if target else list(SELECTOR)
        result = subprocess.run(
            [*client, "--request-timeout=60s", "logs", "--all-containers", *args,
             "--tail=-1", "--prefix=true"],
            stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.PIPE, timeout=left, check=False,
        )
        if result.returncode == 0:
            if result.stderr:
                raise ValueError("unexpected log collection warning")
            if not target:
                return
            target = None
            continue
        pending = starting_scan(result.stderr)
        if not pending or (target and target != pending):
            raise ValueError("log collection failed")
        target = pending
        delay = min(8, 2 ** attempt)
        if attempt == 11 or time.monotonic() + delay >= deadline:
            break
        time.sleep(delay)
    raise ValueError("scan startup exceeded log collection budget")


if __name__ == "__main__":
    try:
        if (os.geteuid() or sys.stdout.isatty() or len(sys.argv) != 2
                or not re.fullmatch(r"lab_check_[0-9a-f]{12}", sys.argv[1])
                or Path("/var/lib/recon-lab-id").read_text().strip() != sys.argv[1]
                or Path("/etc/recon/environment").read_text().strip() != "isolated"
                or Path("/etc/recon/instance").read_text().strip() != sys.argv[1]):
            raise ValueError("invalid guest")
        collect(CLIENT, sys.stdout.buffer)
    except (ValueError, OSError, subprocess.SubprocessError):
        sys.exit("BLOCKED incomplete guest log collection")

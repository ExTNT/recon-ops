"""Confirm an existing maintenance Job and retire its one-use Secret by UID."""
import json
import re
import subprocess
import sys
import time


CLIENT = ("/usr/local/bin/k3s", "kubectl", "--kubeconfig=/etc/rancher/k3s/k3s.yaml", "-n", "recon")
UID = r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"
JOB = r"maintenance-(?:freeze|open|status|bootstrap|enroll|rotate)-[a-z0-9]{5,32}"
SECRET = r"maintenance-(?:bootstrap|enroll|rotate)-[a-f0-9]{32}"


def identity(name, uid, pattern):
    if not re.fullmatch(pattern, name) or not re.fullmatch(UID, uid):
        raise ValueError("invalid maintenance object identity")


def disconnected(message):
    # Never print a kubectl error with a request body, key or credential.
    if not message or len(message) > 8192:
        return False
    message = message.lower()
    if any(s in message for s in (b"forbidden", b"unauthorized", b"notfound", b"not found",
                                  b"conflict", b"badrequest", b"certificate", b"timed out waiting")):
        return False
    return any(s in message for s in (b"connection reset by peer", b"connection refused",
                                       b"was refused", b"unexpected eof", b"i/o timeout"))


def wait_complete(client, name, uid):
    """Only retry a read. Every response must refer to the original create result."""
    identity(name, uid, JOB)
    deadline = time.monotonic() + 80
    for attempt in range(5):
        left = deadline - time.monotonic()
        if left < 1:
            break
        seconds = f"{int(left * 1000)}ms"
        result = subprocess.run(
            [*client, "--request-timeout=" + seconds, "wait", "job.batch/" + name,
             "--for=condition=complete", "--timeout=" + seconds, "-o", "jsonpath={.metadata.uid}"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=left, check=False,
        )
        if result.returncode == 0:
            if result.stdout.strip() != uid.encode():
                raise ValueError("maintenance Job UID changed")
            if time.monotonic() > deadline:
                break
            return
        if not disconnected(result.stderr) or attempt == 4:
            break
        delay = 2 ** attempt
        if time.monotonic() + delay >= deadline:
            break
        print("Maintenance watch interrupted. Checking the same Job again.", file=sys.stderr)
        time.sleep(delay)
    raise ValueError("maintenance completion unconfirmed")


def remove_secret(client, name, uid):
    """DELETE is conditional so a replacement with the same name is never removed."""
    identity(name, uid, SECRET)
    path = "/api/v1/namespaces/recon/secrets/" + name
    body = json.dumps({"apiVersion": "v1", "kind": "DeleteOptions",
                       "preconditions": {"uid": uid}}).encode()
    for attempt in range(3):
        try:
            result = subprocess.run(
                [*client, "--request-timeout=15s", "delete", "--raw", path, "-f", "-"],
                input=body, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=25, check=False,
            )
            retry = not result.returncode or disconnected(result.stderr)
        except subprocess.TimeoutExpired:
            retry = True
        # Even a lost response may follow a committed deletion.
        status = subprocess.run(
            [*client, "--request-timeout=15s", "get", "secret", name, "--ignore-not-found",
             "-o", "jsonpath={.metadata.uid}"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=25, check=False,
        )
        if status.returncode == 0:
            if status.stdout == b"":
                return
            if status.stdout.strip() != uid.encode():
                raise ValueError("temporary Secret UID changed")
        elif not disconnected(status.stderr):
            break
        if not retry:
            break
        if attempt < 2:
            time.sleep(2 ** attempt)
    raise ValueError("temporary Secret deletion unconfirmed")


if __name__ == "__main__":
    actions = {"wait": wait_complete, "remove": remove_secret}
    if len(sys.argv) != 4 or sys.argv[1] not in actions:
        sys.exit("BLOCKED expected a maintenance action, object name and UID")
    try:
        actions[sys.argv[1]](CLIENT, sys.argv[2], sys.argv[3])
    except (ValueError, OSError, subprocess.SubprocessError):
        sys.exit("BLOCKED maintenance status unknown. Inspect the original object and database audit.")

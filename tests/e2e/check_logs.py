"""Verify isolated test logs without printing secret values or offending lines."""
import json
from pathlib import Path
import re
import sys

PATTERN = re.compile(
    rb"(?i)(?:bearer\s+\S{8,}|(?:reconsession|jsessionid)=[^;\s]{8,}|"
    rb"(?:x-csrf-token|authorization|session_token|password|apiToken|set-cookie)[\"']?\s*[:=]\s*[\"']?[^\s]{5,}|"
    rb"postgres(?:ql)?://[^/@\s:]+:[^@/\s]+@|(?:^|\W)(?:T001|T002)(?:$|\W))"
)


def check_logs(config, directories, extra_secrets=()):
    if config.get("environment") != "isolated" or config.get("mode") != "TEST" or config.get("scope_id") != "TEST01":
        raise ValueError("need synthetic, isolated TEST01 credentials")
    secrets = [user["password"].encode() for user in config["users"]]
    secrets.extend(extra_secrets)
    if not config["users"] or not all(isinstance(v,bytes) and v for v in secrets):
        raise ValueError("empty password checks")
    files = lines = 0
    for directory in directories:
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError("expected a non-symlink log directory")
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise ValueError("symlink in logs")
            if not path.is_file():
                continue
            files += 1
            with path.open("rb") as source:
                for line in source:
                    lines += 1
                    if PATTERN.search(line) or any(secret in line for secret in secrets):
                        raise ValueError(f"log file {files}, line count {lines} failed privacy check")
    if not lines:
        raise ValueError("missing log evidence")
    print(f"isolated log privacy checks passed for {files} files, {lines} lines")
    return files,lines


if __name__ == "__main__":
    check_logs(json.loads(Path(sys.argv[1]).read_text()), [Path(d) for d in sys.argv[2:]])

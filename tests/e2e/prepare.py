#!/usr/bin/env python3
"""Create fresh synthetic credentials locally. Never contact the target."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", required=True)
    parser.add_argument("--ca-file", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", args.instance):
        parser.error("invalid instance id")
    ca = args.ca_file.resolve()
    if not ca.is_file():
        parser.error("ca-file must be a regular file")
    os.umask(0o077)
    out = args.output.resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("use a private directory outside the source tree")
    out.mkdir(mode=0o700)
    identities = ["ADMIN", "OPS", "HANDLER", "SOURCE_A", "SOURCE_B", "REVIEWER", "RECIPIENT", "AUDITOR"]
    users = [{"username": "e2e_" + role.lower(), "person": "staff_" + role.lower(),
              "roles": [role], "password": secrets.token_urlsafe(25)} for role in identities]
    seed = {"scope_id": "TEST01", "mode": "TEST", "users": users}
    config = dict(seed, environment="isolated", confirm="RUN-ISOLATED-E2E",
                  instance=args.instance, ca_file=str(ca))
    for name, data in (("bootstrap.json", seed), ("e2e.json", config)):
        with (out / name).open("x") as f:
            json.dump(data, f)
    print("Created isolated bootstrap.json and e2e.json in a private directory")


if __name__ == "__main__":
    main()

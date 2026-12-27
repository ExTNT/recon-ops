#!/usr/bin/env python3
"""Validate an offline Fedora repository with a private RPM keyring."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile

# Fedora 44, PGDG Fedora and Rancher keys. Third-party keys may sign only their own package.
FEDORA = "36f612dcf27f7d1a48a835e4dbfcf71c6d9f90a6"
VENDOR = {
    "pgbackrest": ("pgdg.asc", "d4bf08ae67a0b4c7a1dbccd240bca2b408b40d20",
                   "a70c9527426017d00fa4e6f9d2941d515357a27a7be82e155248ece53bbe5453"),
    "k3s-selinux": ("rancher.asc", "c8cff216455126e9b9c918be925ea29ae257814a",
                    "7d2415f7fc532c365c8874bfad966566daaa0d04a9a5ba14d1db6080a9c12629")
}
TOOLS = """nginx-core make rsync sqlite age logrotate python3-pyyaml postgresql16-server postgresql16
container-selinux policycoreutils-python-utils checkpolicy iptables-nft iproute conntrack-tools
chrony tar gzip zstd jq socat openssl e2fsprogs audit kmod""".split()


def require(ok, message):
    if not ok:
        raise SystemExit("BLOCKED " + message)


def check_signature(name, log):
    expected = VENDOR[name][1] if name in VENDOR else FEDORA
    good = re.findall(r"Header OpenPGP [^\n]* signature, key fingerprint: ([a-f0-9]+): OK", log)
    require(good == [expected], "unexpected RPM signature for " + name + " expected " + expected)


def verify(root):
    files = sorted(root.glob("*.rpm"))
    require(files and all(f.is_file() and not f.is_symlink() and
                          re.fullmatch(r'[a-zA-Z0-9_.+~^-]+[.]rpm', f.name) for f in files), "missing or unsafe RPM")
    keys = [Path("/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-x86_64")]
    for filename, _, expected in VENDOR.values():
        f = root/"keys"/filename
        require(f.is_file() and not f.is_symlink() and hashlib.sha256(f.read_bytes()).hexdigest() == expected,
                f"{f} expected {expected}")
        keys.append(f)
    with tempfile.TemporaryDirectory(prefix="recon-rpm-") as tmp:
        args = ["--dbpath", tmp]
        env = dict(os.environ, LC_ALL="C")
        subprocess.run(["rpmkeys", *args, "--import", *keys], env=env, check=True)
        signatures = subprocess.check_output(["rpmkeys", *args, "-Kv", *files], text=True, env=env)
        identities = subprocess.check_output(["rpm", *args, "-qp", "--qf", "%{NAME} %{ARCH}\\n", *files],
                                            text=True, env=env).splitlines()
    parts = re.split(r"(?m)^(/[^\n]+[.]rpm):\n", signatures)
    require(len(identities) == len(files) and len(parts) == 2*len(files)+1, "unexpected RPM listing")
    packages = {}
    for seq, (f, ident) in enumerate(zip(files, identities)):
        name, architecture = ident.split()
        require(architecture in {"x86_64", "noarch"} and name not in packages, f"duplicate or foreign RPM {name}")
        require(parts[2*seq+1] == str(f), "RPM path mismatch")
        check_signature(name, parts[2*seq+2])
        packages[name] = f
    missing = (set(TOOLS) | VENDOR.keys()) - packages.keys()
    require(not missing, "missing RPMs " + ", ".join(sorted(missing)))
    print(f"{len(files)} RPM signatures, package identities and architectures verified", flush=True)
    return packages


def main(action, root):
    root = root.resolve(strict=True)
    packages = verify(root)
    if action == "index":
        # DNF validates Fedora repo signatures normally. Pass the two independently
        # verified packages locally so their signing keys need no global trust.
        exclude = ["--excludes=" + packages[name].name for name in VENDOR]
        subprocess.run(["createrepo_c", "--quiet", *exclude, str(root)], check=True)
    require((root/"repodata/repomd.xml").is_file(), "missing rpms/repodata/repomd.xml")
    if action == "install":
        require(os.geteuid() == 0, "installation requires root")
        cmd = ["dnf", "-y", "--no-plugins", "--repo=recon-media",
               "--repofrompath=recon-media," + root.as_uri(), "--setopt=install_weak_deps=False",
               "--setopt=recon-media.pkg_gpgcheck=True", "--setopt=recon-media.metadata_expire=0",
               "--setopt=recon-media.gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-x86_64",
               "--setopt=recon-media.skip_if_unavailable=False", "install", *TOOLS,
               *(packages[name] for name in VENDOR)]
        result = subprocess.run(cmd, check=False)
        require(result.returncode == 0, f"offline DNF transaction exited {result.returncode}")


if __name__ == "__main__":
    require(len(sys.argv) == 3 and sys.argv[1] in {"verify", "index", "install"}, "rpms.py index|verify|install RPMS")
    main(sys.argv[1], Path(sys.argv[2]))

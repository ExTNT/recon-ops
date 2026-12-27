#!/usr/bin/env bash
# Called inside a new user and private mount namespace by ops/test-db.sh.
# The only mount point is an empty directory inside this test's private PG
# socket directory. PostgreSQL itself continues to run outside this namespace.
set -euo pipefail
[[ $# == 2 && $EUID == 0 && $1 =~ ^/tmp/recon-pg\.[[:alnum:]]{8}$ &&
    $1 == "$RECON_TEST_SOCKET" && $2 =~ ^(bytes|inodes)$ ]] || exit 3
read -r ns_uid host_uid count </proc/self/uid_map
[[ $ns_uid == 0 && $host_uid -gt 0 && $count == 1 &&
    -n $RECON_PARENT_MOUNT && $RECON_PARENT_MOUNT != "$(readlink /proc/self/ns/mnt)" &&
    $(realpath -e "$1") == "$1" && -S $1/.s.PGSQL.5432 && $(stat -c '%a' "$1") == 700 ]] || exit 3
export TMPDIR=$1/private-space RECON_SPACE_MODE=$2
mkdir -m 0700 "$TMPDIR"
mount -t tmpfs -o rw,nosuid,nodev,noexec,size=8m,nr_inodes=512,mode=0700 tmpfs "$TMPDIR"
trap 'umount "$TMPDIR"; rmdir "$TMPDIR"' EXIT
[[ $(stat -f -c %T "$TMPDIR") == tmpfs &&
   $(stat -c %d "$TMPDIR") != "$(stat -c %d "$1")" ]] || exit 3
echo "Kernel ENOSPC $2. Fresh user and mount namespaces. 8 MiB, 512 inodes. PG outside the test volume."
cd tests/integration
"$1/workflow.test" -test.timeout=5m -test.v -test.run='^TestWorkflow$'

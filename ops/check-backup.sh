#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ $# == 1 ]] || block 'supply instance'
assert_instance "$1"
name=$(cat /mnt/recon-backup/latest)
[[ $name =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]] || block 'missing point'
dir=/mnt/recon-backup/points/$name
base=$(python3 "$RELEASE_ROOT/ops/point.py" verify "$dir" "$1")
[[ $(cat "$dir/config/installed") == "$(cat /etc/recon/installed)" ]] || block 'need a complete recovery point for the installed version'
kn exec db-0 -- pgbackrest --stanza=recon --output=json info | python3 "$RELEASE_ROOT/ops/point.py" chain "$base"
python3 "$RELEASE_ROOT/ops/point.py" verify-cluster "$dir/k3s.db"
then=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["epoch"])' "$dir/point.json")
age=$(($(date +%s)-then))
echo "point=$name age=$age base=$base"
(( age >= 0 && age <= 900 )) || block 'common point age exceeds RPO'

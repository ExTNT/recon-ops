#!/usr/bin/env bash
# A supplied repository is an explicit request to use the locked offline inputs.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -z ${RECON_MAVEN_REPO:-} ]]; then
    exec mvn -f portal/pom.xml verify
fi
umask 027
[[ ! -L portal && ! -L portal/target ]] || { echo 'BLOCKED linked portal output' >&2; exit 3; }
mkdir -p portal/target
tmp=$(mktemp -d "$PWD/portal/target/.verify.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
unset MAVEN_ARGS
python3 -B ops/release.py maven "$RECON_MAVEN_REPO" "$tmp/repository"
# Use the release staging rules so the WAR cannot inherit checkout file modes.
python3 -B ops/release.py portal "$tmp/web"
mvn -o -B "-Dmaven.repo.local=$tmp/repository" -f "$tmp/web/portal/pom.xml" clean verify
mv -fT -- "$tmp/web/portal/target/ops.war" portal/target/ops.war

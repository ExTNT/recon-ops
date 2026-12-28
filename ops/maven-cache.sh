#!/usr/bin/env bash
# Export only the pinned artifacts. No Maven settings, local profiles or tokens.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=ops/common.sh
source ops/common.sh
v=${VERSION:-1.0.0-rc.4}
release_id "$v"
name="recon-maven-$v"
mkdir -p dist
tmp=$(mktemp -d dist/.maven.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
python3 -B ops/release.py maven "${RECON_MAVEN_REPO:-$HOME/.m2/repository}" "$tmp/$name"
(cd "$tmp/$name" && sha256sum -c --quiet ../../../deploy/maven.sha256)
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime=@0 -C "$tmp" -cf - "$name" | gzip -n >"$tmp/archive"
if [[ -e dist/$name.tar.gz ]]; then
    cmp "$tmp/archive" "dist/$name.tar.gz" || block 'Maven cache collision'
else
    mv "$tmp/archive" "dist/$name.tar.gz"
fi
sha256sum "dist/$name.tar.gz"

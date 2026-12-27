#!/usr/bin/env bash
# Verify the source-release pair away from any installed instance or running service.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=ops/common.sh
source ops/common.sh
[[ $# == 1 && -d $1 && -f $1/version ]] || block 'specify extracted release directory'
[[ $EUID != 0 ]] || block 'use an unprivileged build account'
pkg=$(realpath -e "$1")
v=$(cat "$pkg/version")
release_id "$v"
python3 -B ops/release.py verify "$pkg" "$v"
python3 -B ops/release.py sources "$pkg/SOURCE.sha256"
python3 -B ops/installed_docs.py "$pkg"
unset GOROOT GOFLAGS GOEXPERIMENT GOAMD64 MAVEN_ARGS
export GOENV=off GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOWORK=off CGO_ENABLED=0
[[ $(head -n1 "$pkg/go-modules.txt") == "recon: $(go env GOVERSION)" ]] || block 'Go toolchain differs from package metadata'
[[ $(go env GOVERSION) =~ ^go1[.]26[.]12(-X:nodwarf5)?$ && $(go env GOOS) == linux && $(go env GOARCH) == amd64 ]] || block 'Go 1.26.12 Linux amd64 required'
info=$(mvn --version)
[[ $info == *'Apache Maven 3.9.11 '* && $info == *'Java version: 17.0.21.1,'* && $(javac -version 2>&1) == javac\ 17.0.21.1 ]] || block 'Maven 3.9.11 and JDK 17.0.21.1 required'
tmp=$(mktemp -d /tmp/recon-rebuild.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/portal"
cp -a portal/src portal/pom.xml "$tmp/portal/"
export GOCACHE="$tmp/go-cache" GOPATH="$tmp/go"
go build -mod=vendor -buildvcs=false -trimpath -ldflags "-X main.version=$v" -o "$tmp/recon" ./cmd/recon
go build -mod=vendor -buildvcs=false -trimpath -o "$tmp/recon-load" ./tests/perf
python3 -B ops/release.py maven "${RECON_MAVEN_REPO:-$HOME/.m2/repository}" "$tmp/maven"
mvn -o -B -Dmaven.repo.local="$tmp/maven" -f "$tmp/portal/pom.xml" clean verify
for file in recon recon-load; do
    cmp "$tmp/$file" "$pkg/$file" || block "different $file"
done
cmp "$tmp/portal/target/ops.war" "$pkg/ops.war" || block 'different ops.war'
(cd "$pkg" && sha256sum recon recon-load ops.war SOURCE.sha256)
echo "PASS $v offline rebuild. Both Go binaries and the WAR are byte-identical."

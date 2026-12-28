#!/usr/bin/env bash
# Build from the same declared sources that are shipped in the clear.
set -euo pipefail
umask 027
cd "$(dirname "$0")/.."
unset GOROOT GOFLAGS GOEXPERIMENT GOAMD64
export GOENV=off GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOWORK=off CGO_ENABLED=0
v=${VERSION:-1.0.0-rc.4}
[[ $v =~ ^[0-9]+[.][0-9]+[.][0-9]+(-[A-Za-z0-9.-]+)?$ && ${ARCH:-amd64} == amd64 && $(go env GOOS) == linux && $(go env GOARCH) == amd64 ]] || exit 2
war=portal/target/ops.war
if [[ -n ${RELEASE_DIR:-} ]]; then
    pkg=$(realpath -e "$RELEASE_DIR")
    python3 -B ops/release.py verify "$pkg" "$v"
    war=$pkg/ops.war
fi
[[ -f $war && -s $war && ! -L $war ]] || { echo 'BLOCKED build ops.war first'; exit 3; }
mkdir -p dist
temp=$(mktemp -d dist/.components.XXXXXXXX)
trap 'rm -rf -- "$temp"' EXIT
name="recon-components-$v-linux-amd64"
out="$temp/$name"
python3 -B ops/source_tree.py "$out"
(
    cd "$out"
    go test -mod=vendor -buildvcs=false -count=1 ./db
    go build -buildvcs=false -mod=vendor -trimpath -ldflags "-X main.version=$v" -o recon ./cmd/recon
    go build -buildvcs=false -mod=vendor -trimpath -o recon-load ./tests/perf
)
[[ $("$out/recon" version) == "$v" ]] || { echo 'BLOCKED wrong binary version'; exit 3; }
install -m 0640 "$war" "$out/ops.war"
if [[ -n ${RELEASE_DIR:-} ]]; then
    for file in recon recon-load ops.war; do cmp "$out/$file" "$pkg/$file"; done
    install -m 0640 "$pkg/SOURCE.sha256" "$out/SOURCE.sha256"
    python3 -B "$out/ops/release.py" sources "$out/SOURCE.sha256"
    echo 'component sources and binaries match deployment package'
fi
(cd "$out" && go version -m recon >go-modules.txt)
printf '工程组件包 %s\n含源码、Go 静态程序和 OCI 镜像、门户 WAR 以及运维文件。正式离线安装采用完整部署包。验证范围见 docs/acceptance.md。\n' "$v" >"$out/COMPONENTS.txt"
python3 -B ops/component.py "$out" "$v"
(cd "$out" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >"$temp/checks"
mv "$temp/checks" "$out/CHECKSUMS"
(cd "$out" && sha256sum --quiet -c CHECKSUMS)
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime=@0 -C "$temp" -cf - "$name" | gzip -n >"$temp/archive"
mv "$temp/archive" "dist/$name.tar.gz"
(cd dist && sha256sum "$name.tar.gz" >"$name.tar.gz.sha256" && cat "$name.tar.gz.sha256")

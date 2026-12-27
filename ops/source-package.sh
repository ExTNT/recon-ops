#!/usr/bin/env bash
# Package verified engineering components. No external image or credential is used.
set -euo pipefail
cd "$(dirname "$0")/.."
v=${VERSION:-1.0.0-rc.1}
[[ $v =~ ^[0-9]+[.][0-9]+[.][0-9]+(-[A-Za-z0-9.-]+)?$ && ${ARCH:-amd64} == amd64 && $(go env GOOS) == linux && $(go env GOARCH) == amd64 ]] || exit 2
war=portal/target/ops.war
if [[ -n ${RELEASE_DIR:-} ]]; then
    pkg=$(realpath -e "$RELEASE_DIR")
    python3 -B ops/release.py verify "$pkg" "$v"
    python3 -B ops/release.py sources "$pkg/SOURCE.sha256"
    war=$pkg/ops.war
fi
[[ -s $war && -x bin/recon && $(bin/recon version) == "$v" ]] || { echo 'BLOCKED build ops.war and recon first'; exit 3; }
mkdir -p dist
temp=$(mktemp -d dist/.components.XXXXXXXX)
trap 'rm -rf -- "$temp"' EXIT
name="recon-components-$v-linux-amd64"
out="$temp/$name"
mkdir "$out"
cp -a Makefile .gitignore ./*.mk ./*.md go.mod go.sum cmd configs contracts db deploy docs internal ops portal runbooks tests vendor "$out/"
rm -rf -- "$out/portal/target"
find "$out" -type d -name __pycache__ -prune -exec rm -rf -- '{}' +
find "$out" -type f -name '*.log' -delete
cp bin/recon "$war" "$out"
CGO_ENABLED=0 go build -buildvcs=false -mod=vendor -trimpath -o "$out/recon-load" ./tests/perf
if [[ -n ${RELEASE_DIR:-} ]]; then
    for file in recon recon-load ops.war; do cmp "$out/$file" "$pkg/$file"; done
    cp "$pkg/SOURCE.sha256" "$out/"
    python3 -B "$out/ops/release.py" sources "$out/SOURCE.sha256"
    echo 'component sources and binaries match deployment package'
fi
go version -m "$out/recon" >"$out/go-modules.txt"
printf '工程组件包 %s\n含源码、Go 静态程序和 OCI 镜像、门户 WAR 以及运维文件。正式离线安装采用完整部署包。验证范围见 docs/acceptance.md。\n' "$v" >"$out/COMPONENTS.txt"
python3 -B ops/component.py "$out" "$v"
(cd "$out" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >"$temp/checks"
mv "$temp/checks" "$out/CHECKSUMS"
(cd "$out" && sha256sum --quiet -c CHECKSUMS)
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime=@0 -C "$temp" -cf - "$name" | gzip -n >"$temp/archive"
mv "$temp/archive" "dist/$name.tar.gz"
(cd dist && sha256sum "$name.tar.gz" >"$name.tar.gz.sha256" && cat "$name.tar.gz.sha256")

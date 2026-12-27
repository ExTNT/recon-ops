#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=ops/common.sh
source ops/common.sh
umask 027
v=${1:-} arch=${2:-}
fail() { echo "BLOCKED $*" >&2; exit 3; }
[[ $v =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9.-]+)?$ && $arch == amd64 && $(uname -m) == x86_64 ]] || fail 'version/architecture'
output="dist/recon-ops-$v-linux-$arch"
[[ ! -e $output && ! -e $output.tar.gz ]] || fail 'release exists'
missing=()
for c in go javac mvn docker tar sha256sum kubectl; do command -v "$c" >/dev/null || missing+=("$c"); done
[[ -n ${OFFLINE_DIR:-} && -s $OFFLINE_DIR/SHA256SUMS && -s $OFFLINE_DIR/images.json ]] || missing+=(OFFLINE_DIR/SHA256SUMS OFFLINE_DIR/images.json)
(( ${#missing[@]} == 0 )) || fail "${missing[*]}"
inputs=$(realpath -e "$OFFLINE_DIR")
repository=$(realpath -e "${RECON_MAVEN_REPO:-$HOME/.m2/repository}") || fail 'missing Maven repository'
unset GOROOT GOFLAGS GOEXPERIMENT GOAMD64 MAVEN_ARGS
export GOENV=off GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOWORK=off
[[ $(go env GOVERSION) =~ ^go1[.]26[.]12(-X:nodwarf5)?$ && $(javac -version 2>&1) == javac\ 17.0.21.1 ]] || fail 'Go 1.26.12 JDK 17'
maven_version=$(mvn --version)
[[ $maven_version == *'Apache Maven 3.9.11 '* && $maven_version == *'Java version: 17.0.21.1,'* ]] ||
    fail 'Maven 3.9.11 and JDK 17.0.21.1 required'
docker info >/dev/null || fail 'docker'
python3 -B ops/release.py inputs "$inputs" "$v"
python3 -B ops/rpms.py verify "$inputs/rpms"
mkdir -p dist
tmp=$(mktemp -d "$PWD/dist/.release.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
workspace=$PWD
# Keep the Go compiler, Maven, documentation, scripts and Docker context
# on one enumerated snapshot, even when local caches live in the checkout.
python3 -B ops/source_tree.py "$tmp/source"
cd "$tmp/source"
RELEASE_ROOT=$PWD
# Validate the exact embedded SQL before creating any versioned images.
CGO_ENABLED=0 go test -mod=vendor -buildvcs=false -count=1 ./db
mkdir "$tmp/pkg" "$tmp/images"
pkg=$(realpath "$tmp/pkg")
cp -a ops deploy db docs runbooks contracts configs README.md "$pkg/"
stage_e2e "$pkg"
python3 -B ops/installed_docs.py "$pkg" --stage
find "$pkg" -name __pycache__ -type d -prune -exec rm -rf '{}' +
cp -a "$inputs"/{SHA256SUMS,images.json,k3s,k3s-airgap-images-amd64.tar.zst,install.sh,rpms,deb} "$pkg/"
# Downloads commonly arrive as mode 0644. Store executable permissions in the tarball.
chmod 0755 "$pkg/k3s"
printf '%s\n' "$v" >"$pkg/version"
CGO_ENABLED=0 go build -mod=vendor -buildvcs=false -trimpath -ldflags "-X main.version=$v" -o "$pkg/recon" ./cmd/recon
CGO_ENABLED=0 go build -mod=vendor -buildvcs=false -trimpath -o "$pkg/recon-load" ./tests/perf
python3 -B ops/release.py maven "$repository" "$tmp/maven"
python3 -B ops/release.py portal "$tmp/web"
mvn -o -B -Dmaven.repo.local="$(realpath "$tmp/maven")" -f "$tmp/web/portal/pom.xml" clean verify
cp "$tmp/web/portal/target/ops.war" "$pkg/"
python3 -B ops/source_tree.py war "$pkg/ops.war"
cp -a deploy/images/. deploy/backup/pgbackrest.conf "$pkg"/{ops.war,recon,deb} "$tmp/images/"
for app in engine db portal prometheus alertmanager; do
    tag="localhost/recon/$app:$v"
    if docker image inspect "$tag" >/dev/null 2>&1; then fail "refusing to overwrite tag $tag"; fi
    if [[ $app == engine ]]; then
        docker build --network none -t "$tag" -f deploy/images/Enginefile "$tmp/images"
    else
        base=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$inputs/images.json" "$app")
        [[ $(docker image inspect "$base" -f '{{.Architecture}}') == "$arch" ]] || fail "$app base"
        case $app in
           db) docker build --network none -t "$tag" --build-arg "BASE=$base" -f deploy/images/Databasefile "$tmp/images";;
           portal) docker build --network none -t "$tag" --build-arg "BASE=$base" -f deploy/images/Portalfile "$tmp/images";;
           *) docker tag "$base" "$tag";;
        esac
    fi
    docker image save --platform=linux/amd64 "$tag" -o "$pkg/$app.tar"
done
(cd "$pkg" && go version -m recon >go-modules.txt)
cp portal/pom.xml "$pkg/"
python3 ops/release.py lock "$pkg" "$v"
(cd "$pkg" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >"$tmp/checks"
mv "$tmp/checks" "$pkg/CHECKSUMS"
python3 ops/release.py verify "$pkg" "$v"
cd "$workspace"
mv "$pkg" "$output"
tar -C dist -czf "$output.tar.gz" "$(basename "$output")"
sha256sum "$output.tar.gz"

#!/usr/bin/env bash
# Developer build with provided, locally verified jars. Release packaging uses Maven.
set -euo pipefail
cd "$(dirname "$0")"
: "${RECON_JAVA:=java}"
for name in SERVLET_JAR GSON_JAR JUNIT_JAR; do
  [[ -r ${!name:-} ]] || { echo "BLOCKED: missing $name (see docs/portal.md)" >&2; exit 2; }
done
command -v "$RECON_JAVA" >/dev/null || { echo 'BLOCKED: missing Java compiler runtime' >&2; exit 2; }
[[ $(sha256sum "$GSON_JAR" | cut -d' ' -f1) == dd0ce1b55a3ed2080cb70f9c655850cda86c206862310009dcb5e5c95265a5e0 ]] ||
  { echo 'BLOCKED: expected Gson 2.13.2' >&2; exit 2; }
mkdir -p target
work=$(mktemp -d target/local.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cp -r src/main/webapp "$work/ops"
web="$work/ops/WEB-INF"
mkdir -p "$web"/{classes,lib} "$work/test"
cp "$GSON_JAR" "$web/lib/gson-2.13.2.jar"
compiler=("$RECON_JAVA" -m jdk.compiler/com.sun.tools.javac.Main --release 17 -encoding UTF-8)
cp="$SERVLET_JAR:$GSON_JAR"
"${compiler[@]}" -cp "$cp" -d "$web/classes" src/main/java/cn/recon/*.java
cp="$cp:$JUNIT_JAR:$web/classes"
"${compiler[@]}" -cp "$cp" -d "$work/test" src/test/java/cn/recon/*.java
"$RECON_JAVA" -cp "$cp:$work/test" cn.recon.GatewayTest
if [[ -n ${JETTY_TEST_LIB:-} ]]; then
  [[ -d "$JETTY_TEST_LIB" ]] || { echo 'BLOCKED: missing optional Jetty 12 test jars' >&2; exit 2; }
  it_path=$(printf '%s:' "$JETTY_TEST_LIB"/*.jar)
  "${compiler[@]}" -cp "$it_path$web/classes:$GSON_JAR" -d "$work/test" src/it/java/cn/recon/*.java
  "$RECON_JAVA" -cp "$it_path$web/classes:$GSON_JAR:$work/test" cn.recon.ServletCheck
fi
"$RECON_JAVA" -m jdk.jartool/sun.tools.jar.Main --create --file "$work/ops.war" \
  --date=2026-12-18T00:00:00Z -C "$work/ops" .
mv "$work/ops.war" target/ops.war
sha256sum target/ops.war

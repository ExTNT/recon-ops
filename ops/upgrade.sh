#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/lifecycle.sh
source "$(dirname "$0")/lifecycle.sh"
action=upgrade
if [[ ${1:-} == --rollback ]]; then action=rollback; shift; fi
[[ $# == 4 && $1 == --apply ]] || block "dry run. $action --apply INSTANCE PACKAGE CHANGE. Review runbooks/change.md"
instance=$2
pkg=$(realpath -e "$3")
change=$4
assert_instance "$instance"
lock_instance
version=$(cat "$pkg/version")
release_id "$version"
require_change "$change" "$instance" "$action" "$version"
journal_open "$change"
prior=$(cat /etc/recon/installed)
from=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["from_version"])' "$journal/approval")
[[ $prior == "$from" || $prior == "$version" ]] || block 'unexpected installed release'
python3 "$RELEASE_ROOT/ops/release.py" verify "$pkg" "$version"
if [[ $prior == "$version" && -f $journal/complete ]]; then "$RELEASE_ROOT/ops/verify.sh"; exit; fi
require_change --begin "$change" "$instance" "$action" "$version"
if [[ $action == rollback ]]; then
    [[ $pkg == "/srv/recon/releases/$version" ]] || block 'rollback requires previous local package'
fi
sql_read 'select checksum from schema_migration order by version' >"$journal/existing-schema"
sha256sum "$pkg"/db/migrations/*.sql | awk '{print $1}' >"$journal/target-schema"
head -n "$(wc -l <"$journal/existing-schema")" "$journal/target-schema" | cmp - "$journal/existing-schema" || block 'incompatible migrations. isolate and restore'
"$RELEASE_ROOT/ops/check-backup.sh" "$instance"
profile=$(cat /etc/recon/profile)
node=$(cat /etc/recon/node)
release=/srv/recon/releases/$version
if [[ ! -d $release ]]; then
    [[ ! -e $release.new && ! -L $release.new ]] || block "review partial copy $release.new"
    cp -a --no-preserve=context,xattr "$pkg" "$release.new"
    chmod -R a+rX,go-w "$release.new"
    chown -R root:root "$release.new"
    mv -T "$release.new" "$release"
    if selinuxenabled; then restorecon -RF "$release"; fi
else
    cmp "$pkg/CHECKSUMS" "$release/CHECKSUMS" || block 'immutable release collision'
fi
python3 "$RELEASE_ROOT/ops/release.py" verify "$release" "$version"
record_stage VERIFIED "$version"
require_change "$change" "$instance" "$action" "$version"
drain "$instance"
kn scale deployment api portal --replicas=0
import_images "$release"
require_change "$change" "$instance" "$action" "$version"
RELEASE_ROOT=$release
stage platform
stage database
wait_rollout statefulset/db
require_change "$change" "$instance" "$action" "$version"
record_stage DATABASE "$version"
# Always migrate with a new uniquely named job. It verifies applied checksums inside the migration lock.
job=$(python3 "$release/ops/render.py" "$profile" "$node" "$instance" "$version" --stage migration --upgrade |
      python3 -c 'import sys,yaml; j=yaml.safe_load(sys.stdin); m=j["metadata"]; m["generateName"]=m.pop("name")+"-"; yaml.safe_dump(j,sys.stdout)' | kn create -f - -o name)
wait_migration "$job"
record_stage MIGRATED "$version"
require_change "$change" "$instance" "$action" "$version"
stage application
install_units
wait_ready "$instance"
book "$journal/after"
cmp "$journal/before" "$journal/after" || block 'published data changed'
require_change "$change" "$instance" "$action" "$version"
ln -s "$release" "/srv/recon/.current.$change.new.$$"
mv -Tf "/srv/recon/.current.$change.new.$$" /srv/recon/current
echo "$version" >/etc/recon/installed.next
mv -f /etc/recon/installed.next /etc/recon/installed
record_stage APPLIED_FROZEN "$version"
touch "$journal/complete"
# Capture a version-matched point before any subsequent activation. The
# service waits for this command's lock. A failed backup keeps the gate shut.
systemctl start --no-block recon-backup.service
echo 'Ready for independent confirmation. Explicitly activate through cutover after review.'

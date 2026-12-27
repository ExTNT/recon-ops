#!/usr/bin/env bash
set -euo pipefail
root=/srv/recon/pgdata
for p in "$root" /mnt/recon-backup; do
    [[ -n ${RECON_INSTANCE:?} && ! -L "$p/.recon-instance" && $(cat "$p/.recon-instance") == "$RECON_INSTANCE" ]] || exit 3
done
[[ ! -L $PGDATA ]] || exit 3
if [[ ! -s $PGDATA/PG_VERSION ]]; then
    [[ ! -e $PGDATA && ! -e $root/.init-consumed && $(cat "$root/.allow-init") == "$RECON_INSTANCE" ]] || exit 3
    mv "$root/.allow-init" "$root/.init-consumed"
else
    [[ $(cat "$PGDATA/PG_VERSION") == 16 ]] || exit 3
fi
exec /usr/local/bin/docker-entrypoint.sh "$@"

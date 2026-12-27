#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
command -v kubectl >/dev/null || { echo 'BLOCKED kubectl'; exit 3; }
for p in compact standard; do
    python3 ops/render.py "$p" test-host sample-inventory 1.0.0-rc.1 | python3 ops/tests/check-deploy.py "$p"
done
if python3 ops/render.py standard bad/name bad/name latest >/dev/null 2>&1; then exit 1; fi
if ops/check-volumes.sh INVALID! 2>/dev/null; then exit 1; fi

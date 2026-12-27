#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 10 ]]; then
    echo 'usage: ops/capacity.sh daily_bytes days db_bytes temp_peak_bytes system_bytes wal_bytes reserve_pct backlog_rows achieved_rows_s incoming_rows_s' >&2
    exit 2
fi
python3 - "$@" <<'PY'
from decimal import Decimal, ROUND_CEILING
import json,sys
daily,days,db,temp,system,wal,reserve,backlog,rate,arrival=map(Decimal,sys.argv[1:])
if not 0<=reserve<100 or days<=0 or any(v<0 or not v.is_finite() for v in [daily,db,temp,system,wal,backlog,rate,arrival]):
    raise SystemExit('invalid capacity inputs')
ceil=lambda x:int(x.to_integral_value(rounding=ROUND_CEILING))
print(json.dumps(dict(required_local_bytes=ceil((daily*days+db+temp+system+wal)*100/(100-reserve)),
    catch_up_seconds=ceil(backlog/(rate-arrival)) if rate>arrival else None,
    feasible=rate>arrival, independent_backup_included=False)))
if rate<=arrival: raise SystemExit(1)
PY

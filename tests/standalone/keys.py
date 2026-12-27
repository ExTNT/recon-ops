"""Black-box cross-check of the installed CLI using SQLite and exact integers.

All inputs are synthetic. Do not import the implementation or build A24 baselines.
"""
from collections import Counter, defaultdict
import hashlib
import itertools
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

DAY = "2026-12-18"
SCOPE = "TEST01"
KEY = ("scope_id", "business_date", "market", "trade_id", "sub_id")
VALUES = ("security_id", "side", "quantity", "amount_minor", "currency", "status")
COLUMNS = KEY + VALUES
LOCATION = ("part_no", "line")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def checked_json(raw, want):
    # Python otherwise considers True, 1 and 1.0 equal.
    def unique(pairs):
        record = dict(pairs)
        assert len(record) == len(pairs), "Duplicate JSON field"
        return record

    got = json.loads(raw, object_pairs_hook=unique)
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True), "CLI differs from SQL reference"
    return got


def trades():
    rows = {"A": [], "B": []}
    # Identical trade IDs in different markets and different sub-IDs are
    # separate. A slash-joined key would sort "1-" before "1" here.
    keys = itertools.product(("X", "X-", "x"), ("01", "1", "1-", "1.", "1_", "1a"),
                             ("0", "00", "01", "1", "a"))
    for n, key in enumerate(keys):
        base = [SCOPE, DAY, *key, "0001", "BUY", str(10**30+n), str(10**31+n), "CNY", "FILLED"]
        alternate = ["0002", "SELL", "2", "0", "HKD", "PARTIALLY_FILLED"]
        other = base.copy()
        case = n % 10
        if 1 <= case <= 6:
            other[len(KEY)+case-1] = alternate[case-1]
        elif case == 7:
            other[5:] = alternate
        if case != 9:
            rows["A"].append(base)
        if case != 8:
            rows["B"].append(other)

    for side, batch in rows.items():
        # Use a distinct security and currency so cumulative totals still fit.
        batch.append([SCOPE, DAY, "Z", "Max", "0", "0003", "BUY", "9"*38,
                      "9"*38 if side == "A" else "0", "USD", "PARTIAL"])
    rows["B"].reverse()
    return rows


def prepare(root, conn, side, rows):
    folder = root / side
    folder.mkdir()
    spec = ",".join(c+" TEXT NOT NULL" for c in COLUMNS)
    conn.execute(f"CREATE TABLE {side} ({spec}, part_no INTEGER, line INTEGER, PRIMARY KEY ({','.join(KEY)}))")
    params = ",".join("?" for _ in COLUMNS+LOCATION)
    parts, totals = [], {}
    count = 6 if side == "A" else 7
    for idx in range(count):
        batch = rows[idx::count]
        raw = (",".join(COLUMNS)+"\n"+"".join(",".join(r)+"\n" for r in batch)).encode("ascii")
        name = f"p{idx+1}.csv"
        (folder/name).write_bytes(raw)
        parts.append(dict(part_no=idx+1, name=name, bytes=len(raw), records=len(batch), sha256=sha(raw)))
        for line, trade in enumerate(batch, 2):
            conn.execute(f"INSERT INTO {side} VALUES ({params})", (*trade, idx+1, line))
            unit = trade[COLUMNS.index("currency")]
            entry = totals.setdefault(unit, dict(currency=unit, amount_minor="0", records=0))
            entry["amount_minor"] = str(int(entry["amount_minor"])+int(trade[COLUMNS.index("amount_minor")]))
            entry["records"] += 1
    manifest = dict(schema_version="trade-csv/v1", scope_id=SCOPE, business_date=DAY, source=side,
                    source_version=1, file_type="trades", generated_at=DAY+"T17:00:00+08:00",
                    zero_declared=False, part_count=count, parts=parts, totals=list(totals.values()))
    raw = json.dumps(manifest, separators=(",", ":")).encode("ascii")
    (folder/"manifest.json").write_bytes(raw)
    print(side, "rows", len(rows), "parts", count, "manifest", sha(raw))


def expected(conn):
    # SQL uses binary text collation separately on all five key components.
    # Never ask SQLite to convert decimal values to floating point.
    sql = """WITH k AS (SELECT {key} FROM A UNION SELECT {key} FROM B)
        SELECT {full}, A.*, B.* FROM k LEFT JOIN A USING ({key}) LEFT JOIN B USING ({key})
        ORDER BY {full}""".format(key=",".join(KEY), full=",".join("k."+k for k in KEY))
    labels = COLUMNS[2:] + LOCATION
    split = len(KEY) + len(COLUMNS) + len(LOCATION)
    differences, counts = [], Counter()
    for row in conn.execute(sql):
        a, b = (dict(zip(labels, x[2:], strict=True)) if x[0] is not None else None
                for x in (row[len(KEY):split], row[split:]))
        if a is None or b is None:
            kind, reasons = ("R", ["ONLY_B"]) if a is None else ("L", ["ONLY_A"])
        else:
            reasons = sorted(c.upper() for c in VALUES if a[c] != b[c])
            kind = "D" if reasons else "M"
        counts[kind] += 1
        if kind == "M":
            continue
        entry = dict(key="/".join(row[:len(KEY)]), kind=kind, reasons=reasons, a=a, b=b)
        if kind == "D" and a["currency"] == b["currency"]:
            entry["delta_minor"] = str(int(a["amount_minor"])-int(b["amount_minor"]))
        differences.append(entry)
    assert counts == {"M": 9, "D": 64, "L": 9, "R": 9}
    assert differences != sorted(differences, key=lambda d: d["key"])
    summary = dict(result="DIFF", count_a=counts["M"]+counts["D"]+counts["L"],
                   count_b=counts["M"]+counts["D"]+counts["R"], matched=counts["M"],
                   different=counts["D"], only_a=counts["L"], only_b=counts["R"], conserved=True)
    return summary, differences


def check_totals(inputs, differences):
    for unit, value in (("currency", "amount_minor"), ("security_id", "quantity")):
        source, result = defaultdict(int), defaultdict(int)
        for side, sign in (("A", 1), ("B", -1)):
            for row in inputs[side]:
                source[row[COLUMNS.index(unit)]] += sign * int(row[COLUMNS.index(value)])
            for entry in differences:
                row = entry[side.lower()]
                if row is not None:
                    result[row[unit]] += sign * int(row[value])
        for key in source.keys() | result.keys():
            assert source[key] == result[key], (unit, key)


def check(program, root, conn):
    print("recon", sha(program.read_bytes()), "SQLite", sqlite3.sqlite_version)
    inputs = trades()
    for side, rows in inputs.items():
        prepare(root, conn, side, rows)
    summary, differences = expected(conn)
    first = None
    for chunk, width in ((128, 2), (4096, 3), (1 << 20, 12)):
        command = [str(program), "check", "--scope", SCOPE, "--business-date", DAY,
                   "--input", str(root), "--work-dir", str(root),
                   "--chunk-bytes", str(chunk), "--fan-in", str(width)]
        raw = subprocess.check_output(command, timeout=60)
        got = checked_json(raw, dict(summary, differences=differences))
        check_totals(inputs, got["differences"])
        checked_json(subprocess.check_output(command+["--summary-only"], timeout=60), summary)
        if first is None:
            first = raw
        assert raw == first
        assert sorted(p.name for p in root.iterdir()) == ["A", "B"]
        print("PASS chunk", chunk, "fan-in", width, "differences", len(differences), sha(raw))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Use python3 -IB tests/standalone/keys.py /path/to/recon with assertions enabled")
    db = sqlite3.connect(":memory:")
    try:
        with tempfile.TemporaryDirectory() as temp:
            check(Path(sys.argv[1]).resolve(strict=True), Path(temp), db)
    finally:
        db.close()

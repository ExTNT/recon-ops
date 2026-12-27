"""Submit an isolated two-person configuration and inspect recovery through the HTTPS gateway."""
import datetime as dt
import json
from pathlib import Path
import sys
import time
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"bench"))
from live import Session, require


def configure(keys, instance):
    admin = Session(keys, "ADMIN")
    dashboard = admin.get("dashboard?scope_id=TEST01")
    require(dashboard["instance_id"] == instance and dashboard["mode"] == "TEST", "isolated TEST01 required")
    start = dt.date(2026, 12, 18)
    today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date()
    require(today >= start + dt.timedelta(days=3), "test dates have not elapsed")
    calendar = {(start + dt.timedelta(days=i)).isoformat(): ("OPEN" if i < 4 else "CLOSED")
                for i in range((today-start).days+12)}
    config = dict(timezone="Asia/Shanghai", start=start.isoformat(), arrival="18:00", deadline="22:00",
                  mapping="trade-csv/v1", owner="e2e_ops", calendar=calendar, retention_days=30, confirmed=False)
    draft = admin.get("config-versions", dict(scope_id="TEST01", reason="isolated reboot", config=config))
    reviewer = Session(keys, "REVIEWER")
    accepted = reviewer.get(f"config-versions/{draft['id']}/approve",
                            dict(scope_id="TEST01", version=draft["version"], reason="reboot test only"))
    require(accepted["state"] == "APPROVED", "calendar not approved")
    print("Synthetic calendar approved by separate TEST login, config", draft["id"])


def candidates(keys, instance):
    reviewer = Session(keys, "REVIEWER")
    dashboard = reviewer.get("dashboard?scope_id=TEST01")
    require(dashboard["instance_id"] == instance and dashboard["mode"] == "TEST", "wrong boot target")
    for day, count, different in [("2026-12-19", 30000, 30000), ("2026-12-20", 1200, 0)]:
        previous = None
        for _ in range(90):
            rows = reviewer.get("batches?scope_id=TEST01&business_date=" + day)["items"]
            require(len(rows) <= 1, "duplicate business date")
            state = rows[0]["state"] if rows else "WAITING_FOR_SCAN"
            if state != previous:
                print(dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), day, state)
                previous = state
            if state == "REVIEW_PENDING":
                result = reviewer.get(f"candidates/{rows[0]['candidate_id']}?scope_id=TEST01")
                stats = result["summary"]
                require(stats["conserved"] and stats["count_a"] == stats["count_b"] == count
                        and stats["different"] == different and stats["matched"] == count - different
                        and stats["only_a"] == stats["only_b"] == 0, "unexpected result or failed conservation")
                require(len(result["digest"]) == 64, "candidate digest")
                print(day, "per source", count, "different", different, "conserved", result["digest"])
                break
            require(state in ("WAITING_FOR_SCAN", "QUEUED", "RUNNING"), "unexpected batch state")
            time.sleep(4)
        else:
            raise SystemExit("candidate read timed out")
    receipts = Session(keys, "RECIPIENT").get("receipts?scope_id=TEST01")["items"]
    require(len(receipts) == len(set(row["report_id"] for row in receipts)) == 2, "receipt mismatch")


def recovery_test(instance, guest, now_ready, tunnel, log):
    keys = json.loads(Path("seed/e2e.json").read_text())
    require(keys["instance"] == instance and keys["mode"] == "TEST" and keys["scope_id"] == "TEST01"
            and keys["environment"] == "isolated" and keys["confirm"] == "RUN-ISOLATED-E2E", "credentials")
    with tunnel():
        configure(keys, instance)
    guest("interrupt")
    started = time.monotonic()
    log("Sending reboot request to isolated guest")
    guest("reboot")
    now_ready()
    log("SSH and synchronized clock", round(time.monotonic()-started, 2), "s")
    guest("resume")
    log("Business read/write reactivated", round(time.monotonic()-started, 2), "s")
    with tunnel():
        candidates(keys, instance)
    elapsed = time.monotonic()-started
    log("Catch-up and historical receipts verified", round(elapsed, 2), "s")
    guest("recovered")
    require(elapsed <= 900, "15 minute reboot budget exceeded")

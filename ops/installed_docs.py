"""Keep the offline manual self-contained without collecting operator data."""
from pathlib import Path
import re
import shutil
import sys


def collect(root, source=None):
    root = root.resolve(strict=True)
    todo = [root / "README.md"]
    for subtree in ("docs", "runbooks"):
        todo.extend(sorted((root / subtree).rglob("*.md")))
    checked = set()
    count = 0
    while todo:
        page = todo.pop()
        if page in checked:
            continue
        checked.add(page)
        for name in re.findall(r"\]\(([^()\s#]+)(?:#[^)]*)?\)", page.read_text()):
            if name.startswith(("https://", "http://")):
                continue
            path = (page.parent / name).resolve()
            if not path.is_relative_to(root) or Path(name).is_absolute():
                raise ValueError("invalid package link in " + page.name)
            rel = path.relative_to(root)
            if not path.exists() and source is not None:
                allowed = {Path("单机证券日终对账平台_Codex生产级详细开发计划.md"),
                           Path("tests/acceptance/index.yaml"), Path("tests/integration/workflow_test.go"),
                           Path("tests/fixtures/calendar/cross-day.json"), Path("tests/perf/main.go"),
                           Path("tests/fixtures/lab/reboot.txt"),
                           Path("tests/lab/README.md"), Path("tests/bench/README.md"), Path("tests/golden/offset.json")}
                if rel not in allowed and not re.fullmatch(r"tests/(bench|perf)/[a-zA-Z0-9.-]+\.ndjson",str(rel)):
                    raise ValueError("missing unapproved package link " + str(rel))
                original = source / rel
                if original.resolve() != original or not original.is_file():
                    raise ValueError("missing or indirect documentation source " + str(rel))
                path.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(original,path)
            if not path.exists():
                raise ValueError("unavailable offline link " + str(rel))
            if path.is_file() and path.suffix == ".md":
                todo.append(path)
            count += 1
    print(len(checked),"offline pages and",count,"relative links verified")


if __name__ == "__main__":
    collect(Path(sys.argv[1]), Path(__file__).resolve().parents[1] if sys.argv[2:]==["--stage"] else None)

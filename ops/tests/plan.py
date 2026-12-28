"""Check engineering references against the supplied plan. Never run a target or approve a case."""
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ops import acceptance

PLAN = "单机证券日终对账平台_Codex生产级详细开发计划.md"
STATES = {"TODO", "IN_PROGRESS", "IMPLEMENTED", "VERIFIED", "BLOCKED"}


def require(value, message):
    if not value:
        raise ValueError(message)


def table(page, prefix, columns):
    records = []
    for line in page.splitlines():
        if re.match(r"^\|\s*" + prefix + r"\d{2}\b", line):
            row = [field.strip() for field in line.strip("|").split("|")]
            require(len(row) == columns and all(row), "表格字段不完整 " + row[0])
            records.append(row)
    return records


def paths(text):
    return re.findall(r"`([^`]+)`", text)


def check_path(root, code, name):
    path = root / name
    require(not Path(name).is_absolute() and ".." not in Path(name).parts and
            path.resolve() == path and (path.is_dir() if name.endswith("/") else path.is_file()),
            f"{code} 缺少工程路径 {name}")


def recipe_targets(rules):
    """Resolve explicit commands and plain Make prerequisite lists without running Make."""
    ready = {target for line in re.findall(r"^([a-z][a-z0-9 -]*):.*\n\t\S", rules, re.M)
             for target in line.split()}
    dependencies = {}
    for names, items in re.findall(r"^([a-z][a-z0-9 -]*):[ \t]+([a-z][a-z0-9 -]*)$", rules, re.M):
        for name in names.split():
            dependencies.setdefault(name, set()).update(items.split())
    while True:
        additions = {name for name, deps in dependencies.items() if deps and deps <= ready} - ready
        if not additions:
            return ready
        ready.update(additions)


def verify(root):
    def read(name):
        return (root / name).read_text(encoding="utf-8")

    plan = read(PLAN)
    headings = re.findall(
        r"^#### (P\d{2}) (.+)\n\n前置任务\s+(.+?)\s+验证入口\s+`make ([a-z-]+)`"
        r"\n\n- \*\*目标文件\*\*\s+(.+)$", plan, re.M)
    require([h[0] for h in headings] == [f"P{i:02}" for i in range(1, 31)], "工单编号不一致")
    progress = table(read("docs/progress.md"), "P", 7)
    require(len(progress) == len(headings), "进度台账条数不符")
    mapped = {}
    for task, alias, dest, _ in table(read("docs/decisions/001-single-host.md"), "P", 4):
        key = task, alias.strip("`")
        require(key not in mapped and paths(dest), task + " 映射重复或缺少实现")
        mapped[key] = paths(dest)
    # Read the explicit recipe declarations only. No command from a document
    # (including installation, drills and operations) is evaluated.
    rules = "\n".join(read(name) for name in ("Makefile", "engine.mk", "ops.mk", "portal.mk"))
    recipes = recipe_targets(rules)
    graph = {}
    requested = used = 0
    for heading, row in zip(headings, progress, strict=True):
        task, title, dependencies, target, locations = heading
        require(row[:2] == [task, title] and row[2] in STATES, task + " 台账标题或状态不符")
        dependencies = [] if dependencies == "无" else dependencies.split("、")
        require(set(dependencies) <= graph.keys(), task + " 前置依赖不成立")
        graph[task] = dependencies
        commands = [word for command in paths(row[4]) for word in command.split()]
        require(target in recipes and target in commands, task + " 验证命令不符")
        require(paths(row[3]) and paths(locations), task + " 缺少文件索引")
        for name in paths(row[3]):
            check_path(root, task, name)
        for name in re.findall(r"results/[a-zA-Z0-9/.-]+", row[5]):
            check_path(root, task, "docs/" + name)
        for name in paths(locations):
            requested += 1
            if (task, name) in mapped:
                used += 1
            for path in mapped.pop((task, name), [name]):
                check_path(root, task, path)
    require(not mapped, "存在未对应计划条目的路径映射")
    matrix = table(plan, "A", 5)
    index = json.loads(read("tests/acceptance/index.yaml"))
    require([r[0] for r in matrix] == [f"A{i:02}" for i in range(1, 27)] and
            len(index) == len(matrix), "验收编号不符")
    covered = set()
    for case, row in zip(index, matrix, strict=True):
        num, tasks, scenario, assertions, evidence = row
        wanted = dict(id=num, task_ids=tasks.split("、"), scenario=scenario,
                      assertions=assertions, evidence=evidence)
        require(all(case.get(k) == v for k, v in wanted.items()), num + " 断言、证据或关联编号不符")
        require(case.get("runner") in {"make " + t for t in recipes}, num + " 未定义验证入口")
        require(case.get("status") in acceptance.STATUS, num + " 验收状态无效")
        if num in acceptance.MANUAL:
            require(case.get("environment") == "operator", num + " 人工核验环境不符")
        else:
            require(case.get("environment") in acceptance.SAFE, num + " 自动核验环境不符")
            acceptance.runner(case)
        covered.update(wanted["task_ids"])
    for code, deps in reversed(graph.items()):
        if code in covered:
            covered.update(deps)
    require(covered == graph.keys(), "验收和依赖未覆盖工单")
    changes = table(read("docs/changes.md"), "V", 5)
    require([r[0].split()[0] for r in changes] == [r[0] for r in table(plan, "V", 4)]
            == [f"V{i:02}" for i in range(1, 8)], "变更记录编号不符")
    print(f"已核对 {len(graph)} 个工单、{sum(map(len, graph.values()))} 条依赖、"
          f"{requested} 个计划路径（含 {used} 个映射）和验证入口。")
    print(f"已核对 {len(index)} 个验收场景和 {len(changes)} 项变更编号。此检查不执行验收或变更。")


if __name__ == "__main__":
    try:
        verify(ROOT)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        sys.exit("计划索引检查失败 " + str(exc)[:200])

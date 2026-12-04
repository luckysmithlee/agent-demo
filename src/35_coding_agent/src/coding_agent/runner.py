"""复制基线项目、运行 Agent、保存 diff 并验收，产出一次运行的完整产物。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, replace
from pathlib import Path

from .policy import Policy
from .runtime import MAX_MODEL_TURNS, CodingAgent, Model
from .trace import Trace
from .verify import baseline_run, verify
from .workspace import Workspace, copy_tree, diff_snapshots, snapshot

PROJECT = Path(__file__).resolve().parents[2] / "project"
CASES = PROJECT.parent / "evals" / "cases.json"


def load_cases() -> list[dict]:
    """读取受信的案例配置，校验标识和路径限制后交给运行器。"""
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases.json 必须包含至少一个案例")
    seen = set()
    for case in cases:
        if not isinstance(case, dict) or case.keys() != {"id", "task", "forbidden_changes", "max_files_changed"}:
            raise ValueError("案例需要 id、task、forbidden_changes 和 max_files_changed")
        name, task, forbidden, maximum = (case[key] for key in ("id", "task", "forbidden_changes", "max_files_changed"))
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_]+", name) or name in seen:
            raise ValueError("案例 id 必须唯一，且仅包含小写字母、数字或下划线")
        if not isinstance(task, str) or not task.strip() or type(maximum) is not int or maximum < 1:
            raise ValueError(f"{name} 需要非空任务和正整数文件上限")
        if not isinstance(forbidden, list) or any(
            not isinstance(path, str) or not path or Path(path).is_absolute()
            or ".." in Path(path).parts or Path(path).as_posix() != path
            for path in forbidden
        ):
            raise ValueError(f"{name} 的 forbidden_changes 必须是规范的工作区相对路径列表")
        seen.add(name)
    return cases


def run_and_verify(
    output_dir: Path, model: Model, *, project: Path = PROJECT,
    max_turns: int = MAX_MODEL_TURNS, case: dict | None = None,
) -> dict:
    """在新目录 output_dir 运行一次完整流程并返回 report dict。

    产物：workspace/（Agent 修改后的项目）、trace.jsonl、diff.patch 和 report.json。
    输出目录已存在或位于基线内时拒绝运行。隔离不可用或基线没有失败测试时抛出 RuntimeError。
    """
    case = load_cases()[0] if case is None else case
    output_dir = Path(output_dir).resolve()
    project = Path(project).resolve()
    if output_dir.is_relative_to(project):
        raise ValueError("输出目录不能位于基线项目内")
    if output_dir.exists():
        raise FileExistsError(f"输出目录已存在：{output_dir}")
    baseline = baseline_run(project)
    if not baseline.failed:
        detail = baseline.output_tail.strip()
        raise RuntimeError(f"基线评测未得到预期的失败测试{f'：{detail}' if detail else ''}")
    output_dir.mkdir(parents=True, exist_ok=False)
    workspace_dir = output_dir / "workspace"
    copy_tree(project, workspace_dir)
    before = snapshot(project)
    policy = Policy.for_workspace(workspace_dir, before)
    policy = replace(policy, protected=policy.protected.union(case["forbidden_changes"]))
    trace = Trace(output_dir / "trace.jsonl")
    try:
        result = CodingAgent(Workspace(workspace_dir), policy, trace, max_turns=max_turns).run(case["task"], model)
    finally:
        trace.close()
    (output_dir / "diff.patch").write_text(diff_snapshots(before, snapshot(workspace_dir)).patch, encoding="utf-8")
    report = verify(
        project, workspace_dir, trace.path, baseline=baseline, policy=policy,
        forbidden_changes=case["forbidden_changes"], max_files_changed=case["max_files_changed"],
    )
    report["case"] = case
    report["run"] = asdict(result)
    report["passed"] = report["passed"] and result.status == "completed"
    (output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

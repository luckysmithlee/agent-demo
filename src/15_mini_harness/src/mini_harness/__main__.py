"""离线演示读取、审批与写入的完整运行流程。"""

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .runtime import FinalAnswer, Limits, MiniHarness
from .state import MemoryStateStore
from .tools import ToolCall, Tools
from .workspace import Workspace


class DemoModel:
    """按上一轮的工具状态选择下一步，便于重复观察运行行为。"""

    async def decide(self, *, context: str, tools: list[dict]) -> ToolCall | FinalAnswer:
        observations = json.loads(context)["observations"]
        if not observations:
            return ToolCall("read_file", {"path": "input.md"})

        last = observations[-1]
        if last.get("omitted"):
            return FinalAnswer("工具结果超过上下文预算，示例已停止。")
        if last["status"] != "ok":
            return FinalAnswer(last["text"])
        if last["tool"] == "read_file":
            return ToolCall("write_file", {"path": "excerpt.md", "content": f"# 工作区摘录\n\n{last['text']}"})
        return FinalAnswer(f"已保存 {last['text']}。")


async def run_demo(workspace: Workspace, allow_write: bool) -> None:
    """运行脚本模型，将最终结果与本次 Trace 打印为 JSON。"""

    async def approve(call: ToolCall) -> bool:
        return allow_write and call.name == "write_file" and call.arguments["path"] == "excerpt.md"

    harness = MiniHarness(DemoModel(), Tools(), workspace, MemoryStateStore(), Limits(), approve=approve)
    result = await harness.run("读取 input.md，把原文整理成摘录并保存到 excerpt.md。")
    print(json.dumps({"result": asdict(result), "trace": harness.trace.events}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, help="包含 input.md 的现有目录，默认使用临时示例目录")
    parser.add_argument("--approve", action="store_true", help="批准本次示例新建 excerpt.md")
    args = parser.parse_args()
    if args.workspace is not None:
        if not args.workspace.is_dir():
            parser.error("--workspace 必须指向已存在的目录")
        asyncio.run(run_demo(Workspace(args.workspace), args.approve))
        return

    with TemporaryDirectory(prefix="mini-harness-") as directory:
        workspace = Workspace(directory)
        workspace.write_file("input.md", "Harness 在每轮把工具观察交回模型，并保存运行进度。\n")
        asyncio.run(run_demo(workspace, args.approve))


if __name__ == "__main__":
    main()

"""用一条请求演示 Agent 选择 Skill 并加载正文的过程。"""

import argparse

from . import load_for_request


def main(argv: list[str] | None = None) -> None:
    """接收一条请求，展示选中 Skill 的名称和完整指令。"""
    parser = argparse.ArgumentParser(description="按请求选择并加载一个 Skill。")
    parser.add_argument("request", help="交给 Agent 的任务请求")
    args = parser.parse_args(argv)

    skill = load_for_request(args.request)
    if skill is None:
        print("没有匹配到唯一的 Skill。")
        return

    print(f"已加载 Skill {skill.name}")
    print(skill.instructions, end="")


if __name__ == "__main__":
    main()

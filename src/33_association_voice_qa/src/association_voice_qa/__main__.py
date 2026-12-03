"""处理单轮终端问答，或启动带审批和会话的本地浏览器面板。"""

import argparse
import sys
from pathlib import Path

from .qa import answer_question
from .voice import VoiceError, speak, transcribe


def main(argv: list[str] | None = None) -> None:
    """解析查询输入，录音和文本共用同一条只读问答路径。"""
    parser = argparse.ArgumentParser(description="协会语音问答 Agent，可查询活动、场地和协会制度。")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--text", metavar="问题", help="以文字提问，可离线运行")
    inputs.add_argument("--audio", metavar="录音文件", type=Path, help="以录音提问，使用 OpenAI 转写")
    inputs.add_argument("--serve", metavar="端口", type=int, nargs="?", const=8000, help="启动本地 Approval UI，默认端口 8000")
    parser.add_argument("--speak", action="store_true", help="用 macOS 普通话语音朗读答案")
    args = parser.parse_args(argv)

    try:
        if args.serve is not None:
            if args.speak or not 1 <= args.serve <= 65535:
                parser.error("浏览器面板需要 1 至 65535 的端口，不能与 --speak 同用。")
            from .server import serve

            serve(args.serve)
            return
        question = args.text
        if args.audio is not None:
            question = transcribe(args.audio)
            print(f"识别结果：{question}", file=sys.stderr)
        answer = answer_question(question)
        print(answer, flush=args.speak)
        if args.speak:
            speak(answer)
    except (OSError, VoiceError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

"""从命令行研究一个技术主题并输出 JSON。"""

import argparse
import json
from dataclasses import asdict

from . import research_topic


def main() -> int:
    parser = argparse.ArgumentParser(description="研究技术主题并给出五条来源与结论")
    parser.add_argument("topic", help="技术主题，如 PostgreSQL 的 MVCC 与事务隔离级别")
    result = research_topic(parser.parse_args().topic)
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    return int(result.error is not None)


if __name__ == "__main__":
    raise SystemExit(main())

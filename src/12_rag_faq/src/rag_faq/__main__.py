"""用内置知识库演示分块、检索与带来源的提示词组装。"""

import argparse

from . import chunk_csv, chunk_faq, chunk_markdown, chunk_python, retrieve

FAQ = [
    ("如何更换参会人？", "请在活动开始前联系报名负责人，并提供替换后的姓名。"),
    ("活动发票在哪里下载？", "登录报名平台，在订单详情中下载电子发票。"),
]

GUIDE = """# 部署手册

## 健康检查

服务启动后访问 `/healthz`。HTTP 200 表示服务可接收请求。

## 数据备份

每天凌晨为数据库创建快照，并保留最近七天的备份。
"""

CLIENT_CODE = """def build_retry_delay(attempt):
    return min(2 ** attempt, 30)


class ApiClient:
    def __init__(self, endpoint):
        self.endpoint = endpoint
"""

SERVICE_TABLE = """服务,响应时限,值班组
报名服务,30 分钟,活动运营
媒体素材,2 小时,"内容组, 设计组"
"""


def main() -> None:
    """读取一个问题，输出可交给模型的提示词或缺少资料的提示。"""
    parser = argparse.ArgumentParser(description="检索示例知识库并组装带来源的 RAG 提示词")
    parser.add_argument("question", help="要查询的问题")
    question = parser.parse_args().question
    chunks = [
        *chunk_faq(FAQ, source="活动 FAQ"),
        *chunk_markdown(GUIDE, source="部署手册"),
        *chunk_python(CLIENT_CODE, source="客户端代码"),
        *chunk_csv(SERVICE_TABLE, source="服务清单"),
    ]
    evidence = retrieve(question, chunks)
    if not evidence:
        print("没有找到与问题匹配的资料。")
        return

    print("请依据以下资料回答问题，并用 [编号] 引用出处。资料不足时请明确说明。")
    print(f"\n问题：{question}")
    for index, chunk in enumerate(evidence, start=1):
        print(f"\n[{index}] {chunk.source} / {chunk.label}\n{chunk.text}")


if __name__ == "__main__":
    main()

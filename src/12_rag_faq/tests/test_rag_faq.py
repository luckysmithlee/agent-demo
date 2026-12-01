import csv
from io import StringIO

import pytest

from rag_faq import chunk_csv, chunk_faq, chunk_markdown, chunk_python, retrieve


def test_faq_keeps_each_question_with_its_answer():
    long_answer = "请在订单页申请。\n" + "附件说明。" * 500
    pairs = iter([("如何退票？", long_answer), ("如何开票？", "请填写发票抬头。")])

    refund, invoice = chunk_faq(pairs, source="售后 FAQ")

    assert refund.kind == invoice.kind == "faq"
    assert refund.source == invoice.source == "售后 FAQ"
    assert "如何退票？" in refund.text
    assert long_answer in refund.text
    assert "如何开票？" not in refund.text
    assert "如何开票？" in invoice.text
    assert "请填写发票抬头。" in invoice.text


def test_markdown_keeps_sections_with_heading_context_and_code_fences():
    document = """文档导读。

# 部署手册
部署环境说明。

## 安装
运行安装命令。

```sh
# 围栏内的注释
make install
```

## 升级
先备份数据。
"""

    preamble, overview, setup, upgrade = chunk_markdown(document, source="deploy.md")

    assert all(
        chunk.kind == "markdown" and chunk.source == "deploy.md"
        for chunk in (preamble, overview, setup, upgrade)
    )
    assert "文档导读。" in preamble.text
    assert "部署环境说明。" in overview.text
    assert "部署手册" in setup.label or "部署手册" in setup.text
    assert "运行安装命令。" in setup.text
    assert "# 围栏内的注释" in setup.text
    assert "make install" in setup.text
    assert "先备份数据。" not in setup.text
    assert "先备份数据。" in upgrade.text


def test_python_keeps_decorators_and_methods_with_their_definitions():
    code = """@trace
async def fetch():
    return "预约详情"

@register
class Booking:
    def confirm(self):
        return "已确认"
"""

    function, cls = chunk_python(code, source="booking.py")

    assert function.kind == cls.kind == "python"
    assert function.source == cls.source == "booking.py"
    assert "@trace" in function.text
    assert "async def fetch()" in function.text
    assert "class Booking" not in function.text
    assert "@register" in cls.text
    assert "class Booking" in cls.text
    assert "def confirm(self)" in cls.text


def test_csv_keeps_column_headers_for_every_logical_row():
    data = '产品,说明\n"套装,甲","第一行\n第二行"\n配件,\n'

    kit, accessory = chunk_csv(data, source="products.csv")

    assert kit.kind == accessory.kind == "table"
    assert kit.source == accessory.source == "products.csv"
    assert list(csv.reader(StringIO(kit.text))) == [["产品", "说明"], ["套装,甲", "第一行\n第二行"]]
    assert list(csv.reader(StringIO(accessory.text))) == [["产品", "说明"], ["配件", ""]]


def test_csv_rejects_rows_with_missing_columns():
    with pytest.raises(ValueError):
        chunk_csv("产品,说明\n配件\n", source="products.csv")


def test_retrieve_ranks_a_relevant_faq_and_returns_no_unrelated_results():
    chunks = chunk_faq(
        [
            ("如何退款？", "请在订单页发起申请。"),
            ("退款期限", "请在订单完成后 7 天内申请。"),
        ],
        source="售后 FAQ",
    )

    assert retrieve("退款期限", iter(chunks), top_k=1) == [chunks[1]]
    assert retrieve("青蛙迁徙", chunks) == []

"""生成隐藏架构标签的人工盲票，并把投票结果汇总成偏好指标。"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path

BALLOT_CSV = "ballot.csv"
BALLOT_HTML = "ballot.html"
BALLOT_KEY = "ballot_key.json"


def _pair(row_single: dict, row_multi: dict) -> dict:
    arms = {"single": row_single, "multi": row_multi}
    order = ["single", "multi"]
    random.Random(row_single["task_id"]).shuffle(order)
    left, right = order
    return {
        "task_id": row_single["task_id"],
        "question": row_single["question"],
        "left": _side(arms[left]),
        "right": _side(arms[right]),
        "_key": {"left": left, "right": right},
    }


def _side(row: dict) -> dict:
    claims = []
    for claim, support in zip(row["result"]["claims"], row["evaluation"]["claim_support"]):
        claims.append({
            "text": claim["text"],
            "source_ids": claim["source_ids"],
            "supported": support["supported"],
        })
    return {
        "answer": row["result"]["answer"],
        "claims": claims,
        "cited_urls": row["evaluation"]["cited_urls"],
        "error": row["result"]["error"],
    }


def generate(report: dict, out_dir: Path) -> dict:
    """写出 ballot.csv、ballot.html 和 ballot_key.json，返回票数。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: dict[tuple[str, str], dict] = {}
    for row in report.get("per_task", []):
        rows[(row["task_id"], row["arm"])] = row
    task_ids = sorted({task_id for task_id, _ in rows})
    pairs = []
    for task_id in task_ids:
        single = rows.get((task_id, "single"))
        multi = rows.get((task_id, "multi"))
        if single and multi:
            pairs.append(_pair(single, multi))

    with (out_dir / BALLOT_CSV).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["task_id", "question", "left_answer", "right_answer", "winner", "note"])
        for pair in pairs:
            writer.writerow([
                pair["task_id"], pair["question"], pair["left"]["answer"], pair["right"]["answer"], "", "",
            ])
    (out_dir / BALLOT_KEY).write_text(json.dumps(
        {pair["task_id"]: pair["_key"] for pair in pairs}, ensure_ascii=False, indent=2
    ), encoding="utf-8")
    (out_dir / BALLOT_HTML).write_text(_html(pairs), encoding="utf-8")
    return {"pairs": len(pairs), "csv": str(out_dir / BALLOT_CSV), "html": str(out_dir / BALLOT_HTML)}


def tally(votes_csv: Path, key_path: Path) -> dict:
    """读取人工投票，把 left/right 还原成 single/multi 并计算多 Agent 胜率。"""
    key = json.loads(key_path.read_text(encoding="utf-8"))
    multi_wins = single_wins = ties = 0
    with votes_csv.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            winner = (row.get("winner") or "").strip().lower()
            if winner not in {"left", "right", "tie"}:
                continue
            if winner == "tie":
                ties += 1
                continue
            mapping = key.get(row["task_id"])
            if not mapping:
                continue
            if mapping[winner] == "multi":
                multi_wins += 1
            else:
                single_wins += 1
    decisive = multi_wins + single_wins
    return {
        "multi_wins": multi_wins,
        "single_wins": single_wins,
        "ties": ties,
        "decisive_votes": decisive,
        "multi_win_rate": multi_wins / decisive if decisive else None,
    }


def _html(pairs: list[dict]) -> str:
    """生成单文件盲票页面；数据内嵌，投票可导出为 CSV。"""
    data = json.dumps([
        {
            "task_id": pair["task_id"],
            "question": pair["question"],
            "left": pair["left"],
            "right": pair["right"],
        }
        for pair in pairs
    ], ensure_ascii=False).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>单 Agent vs 多 Agent 盲票</title>
<style>
body {{ font-family: -apple-system, "PingFang SC", sans-serif; margin: 24px; background: #f6f7f9; color: #1f2329; }}
h1 {{ font-size: 22px; margin-bottom: 4px; }}
p.sub {{ color: #646a73; margin-top: 0; }}
.task {{ background: white; border-radius: 12px; padding: 20px; margin: 18px 0; box-shadow: 0 1px 4px rgba(0,0,0,.06); }}
.question {{ font-weight: 600; font-size: 17px; margin-bottom: 12px; }}
.grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
.card {{ border: 1px solid #dee0e3; border-radius: 10px; padding: 14px; background: #fff; }}
.card h3 {{ margin: 0 0 8px; font-size: 14px; color: #646a73; }}
.answer {{ white-space: pre-wrap; line-height: 1.6; font-size: 14px; }}
.claims {{ margin-top: 10px; font-size: 13px; color: #646a73; }}
.claim {{ margin: 6px 0; }}
.vote {{ margin-top: 12px; display: flex; gap: 18px; align-items: center; font-size: 14px; }}
.note {{ width: 100%; margin-top: 8px; box-sizing: border-box; border: 1px solid #dee0e3; border-radius: 8px; padding: 8px; font: inherit; }}
.bar {{ position: sticky; top: 0; background: #f6f7f9; padding: 10px 0; z-index: 2; }}
button {{ background: #3370ff; color: white; border: 0; border-radius: 8px; padding: 10px 16px; font-size: 14px; cursor: pointer; }}
button.secondary {{ background: white; color: #3370ff; border: 1px solid #3370ff; }}
</style>
</head>
<body>
<div class="bar"><h1>单 Agent vs 多 Agent 盲票</h1>
<p class="sub">左右两侧已隐藏架构标签。请按答案正确性、引用可核对性和阅读体验选择更好的一侧；无法区分时选「差不多」。</p>
<button onclick="exportCsv()">导出投票 CSV</button>
</div>
<div id="app"></div>
<script>
const pairs = {data};
const votes = {{}};
const notes = {{}};
function text(tag, className, value) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = value;
  return node;
}}
function radio(name, value, label, onchange) {{
  const wrap = document.createElement('label');
  const input = document.createElement('input');
  input.type = 'radio';
  input.name = name;
  input.value = value;
  input.addEventListener('change', onchange);
  wrap.append(input, document.createTextNode(' ' + label));
  return wrap;
}}
function render() {{
  const app = document.getElementById('app');
  app.replaceChildren();
  pairs.forEach((p, i) => {{
    const task = document.createElement('div');
    task.className = 'task';
    task.append(text('div', 'question', `${{i + 1}}. ${{p.question}}`));

    const grid = document.createElement('div');
    grid.className = 'grid';
    grid.append(side('left', '左侧', p.left), side('right', '右侧', p.right));
    task.append(grid);

    const vote = document.createElement('div');
    vote.className = 'vote';
    vote.append(
      radio(`v-${{p.task_id}}`, 'left', '左侧更好', () => pick(p.task_id, 'left')),
      radio(`v-${{p.task_id}}`, 'right', '右侧更好', () => pick(p.task_id, 'right')),
      radio(`v-${{p.task_id}}`, 'tie', '差不多', () => pick(p.task_id, 'tie')),
    );
    task.append(vote);

    const note = document.createElement('input');
    note.className = 'note';
    note.placeholder = '可选：说明理由';
    note.addEventListener('input', () => {{ notes[p.task_id] = note.value; }});
    task.append(note);
    app.append(task);
  }});
}}
function side(key, label, value) {{
  const card = document.createElement('div');
  card.className = 'card';
  card.append(text('h3', '', label));
  card.append(text('div', 'answer', value.answer || '（无答案）'));

  const claims = document.createElement('div');
  claims.className = 'claims';
  (value.claims || []).forEach((c) => {{
    const row = document.createElement('div');
    row.className = 'claim';
    row.append(document.createTextNode('• ' + c.text + ' '));
    const source = document.createElement('span');
    source.style.color = '#8f959e';
    source.textContent = `(${{(c.source_ids || []).join(', ')}})`;
    row.append(source);
    claims.append(row);
  }});
  (value.cited_urls || []).forEach((url) => {{
    const row = document.createElement('div');
    row.style.fontSize = '12px';
    row.style.color = '#8f959e';
    row.style.wordBreak = 'break-all';
    row.textContent = url;
    claims.append(row);
  }});
  card.append(claims);
  return card;
}}
function pick(id, value) {{ votes[id] = value; }}
function exportCsv() {{
  const rows = [['task_id','winner','note']];
  pairs.forEach(p => rows.push([p.task_id, votes[p.task_id] || '', notes[p.task_id] || '']));
  const csv = rows.map(r => r.map(v => `"${{String(v).replace(/"/g, '""') }}"`).join(',')).join('\\n');
  const blob = new Blob(["\\ufeff" + csv], {{type: 'text/csv;charset=utf-8;'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = 'ballot_votes.csv'; a.click();
}}
render();
</script>
</body>
</html>
"""

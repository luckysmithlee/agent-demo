"""为 30 个任务构建缓存证据池，让两种架构在同一批资料上对照。

Exa 公开 MCP 对默认 urllib User-Agent 返回 403，因此这里显式带浏览器 UA。
每个任务按 2~3 个查询检索，按 URL 去重后最多保留 12 份文档。
"""

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

TASKS_PATH = Path(__file__).with_name("tasks.jsonl")
CORPUS_PATH = Path(__file__).with_name("corpus.json")
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"
MAX_DOCS = 12


def _read_exa_result(raw: str) -> list[dict]:
    """解析 Exa MCP 的 JSON 或 SSE 应答，返回页面标题、URL 和证据片段。"""
    if not raw.lstrip().startswith("{"):
        events = (json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:"))
        reply = next((event for event in events if event.get("id") == 1), {})
    else:
        reply = json.loads(raw)
    result = reply.get("result") or {}
    if "error" in reply or result.get("isError"):
        raise RuntimeError("Exa 搜索工具返回错误")
    hits = []
    for part in result.get("content", []):
        if part.get("type") != "text":
            continue
        for block in part["text"].strip().split("\n\n---\n\n"):
            title_line, separator, rest = block.partition("\n")
            url_line, _, metadata = rest.partition("\n")
            if not separator or not title_line.startswith("Title:") or not url_line.startswith("URL:"):
                continue
            excerpt = re.split(r"(?m)^(?:Highlights|Text):[ \t]*", metadata, maxsplit=1)
            if len(excerpt) == 2 and excerpt[1].strip():
                hits.append({
                    "title": title_line.removeprefix("Title:").strip(),
                    "url": url_line.removeprefix("URL:").strip(),
                    "excerpt": excerpt[1].strip()[:1200],
                })
    return hits


def search(query: str, *, retries: int = 3) -> list[dict]:
    """调用 Exa 公开 MCP 检索一个查询，失败时指数退避重试。"""
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "web_search_exa",
            "arguments": {
                "query": query,
                "objective": "优先返回官方文档、标准正文、原始论文或项目维护者文章，并给出可引用的证据片段。",
                "numResults": 10,
            },
        },
    }
    request = Request(
        "https://mcp.exa.ai/mcp",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": USER_AGENT,
        },
    )
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with urlopen(request, timeout=25) as response:
                return _read_exa_result(response.read().decode())
        except (HTTPError, OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Exa 检索失败（{type(last_error).__name__}）") from last_error


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def _matches_any(text: str, sets: list[list[str]]) -> bool:
    normalized = _normalize(text)
    return any(all(term.casefold() in normalized for term in terms) for terms in sets)


def _audit(task: dict, docs: list[dict]) -> dict:
    """检查证据池是否覆盖官方域名和每条事实的证据关键词。"""
    hosts = set()
    for doc in docs:
        match = re.match(r"https?://([^/]+)", doc["url"])
        if match:
            hosts.add(match.group(1).removeprefix("www."))
    official = [
        domain for domain in task["official_domains"]
        if any(host == domain or host.endswith(f".{domain}") for host in hosts)
    ]
    facts = []
    for fact in task["facts"]:
        matched = any(_matches_any(doc["excerpt"], fact["evidence_any"]) for doc in docs)
        facts.append({"label": fact["label"], "evidence_found": matched})
    return {"official_found": official, "facts": facts}


def build_corpus(path: Path = CORPUS_PATH, *, limit: int | None = None, workers: int = 3) -> dict:
    """逐任务检索并写入缓存，返回审计摘要。"""
    tasks = [json.loads(line) for line in TASKS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    if limit:
        tasks = tasks[:limit]
    corpus: dict[str, list[dict]] = {}

    def collect(task: dict) -> tuple[str, list[dict]]:
        seen: set[str] = set()
        docs: list[dict] = []
        for query in task["queries"]:
            try:
                hits = search(query)
            except RuntimeError as exc:
                docs.append({"title": f"检索失败：{query}", "url": "https://invalid.local/search-error", "excerpt": str(exc)})
                continue
            for hit in hits:
                url = hit["url"].split("#", 1)[0]
                if not url.startswith(("http://", "https://")) or url in seen:
                    continue
                seen.add(url)
                docs.append({"title": hit["title"], "url": hit["url"], "excerpt": hit["excerpt"]})
                if len(docs) >= MAX_DOCS:
                    break
            if len(docs) >= MAX_DOCS:
                break
        return task["id"], docs

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(collect, task): task["id"] for task in tasks}
        for future in as_completed(futures):
            task_id, docs = future.result()
            corpus[task_id] = docs
            print(f"[corpus] {task_id}: {len(docs)} docs", flush=True)

    path.write_text(json.dumps(corpus, ensure_ascii=False, indent=2), encoding="utf-8")
    audits = {task["id"]: _audit(task, corpus.get(task["id"], [])) for task in tasks}
    missing_official = [task_id for task_id, audit in audits.items() if not audit["official_found"]]
    missing_facts = {
        task_id: [fact["label"] for fact in audit["facts"] if not fact["evidence_found"]]
        for task_id, audit in audits.items() if any(not fact["evidence_found"] for fact in audit["facts"])
    }
    print(json.dumps({"tasks": len(tasks), "missing_official": missing_official, "missing_facts": missing_facts},
                     ensure_ascii=False, indent=2))
    return {"tasks": len(tasks), "missing_official": missing_official, "missing_facts": missing_facts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="只构建前 N 个任务")
    parser.add_argument("--workers", type=int, default=3, help="并发检索数")
    parser.add_argument("--out", type=Path, default=CORPUS_PATH, help="证据池输出路径")
    args = parser.parse_args()
    build_corpus(args.out, limit=args.limit, workers=args.workers)

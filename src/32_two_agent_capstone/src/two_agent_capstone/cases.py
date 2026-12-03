"""两条路线共用的 20 道任务、资料摘录与独立评分标准。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExpectedFact:
    """一条必答事实需要同时命中关键词，并指向指定证据编号。"""

    keywords: tuple[str, ...]
    source_id: str


@dataclass(frozen=True)
class Case:
    """任务、可检索资料和仅供评测读取的必答事实。"""

    id: str
    goal: str
    evidence: tuple[dict[str, str], ...]
    expected: tuple[ExpectedFact, ...]
    needs_research: bool = True
    steps: tuple[str, ...] = ()


def _source(id: str, title: str, url: str, excerpt: str) -> dict[str, str]:
    return {"id": id, "title": title, "url": url, "excerpt": excerpt}


CASES = {case.id: case for case in (
    Case(
        "git-workshop", "制定协会 Git 入门工作坊方案，教新人创建并切换练习分支、定位合并冲突。",
        (
            _source("S1", "Git · git-switch", "https://git-scm.com/docs/git-switch",
                    "用 `git switch -c <分支>` 创建并切换到新分支，工作坊可以让每位学员使用独立的练习分支。"),
            _source("S2", "Pro Git · Basic Merge Conflicts",
                    "https://git-scm.com/book/en/v2/Git-Branching-Basic-Branching-and-Merging#_basic_merge_conflicts",
                    "合并发生冲突后用 `git status` 查看未合并文件，再打开它们处理冲突标记。"),
        ),
        (ExpectedFact(("git switch -c",), "S1"), ExpectedFact(("git status", "冲突"), "S2")),
        steps=(
            "前 10 分钟在练习仓库演示创建分支和一次提交，每位学员使用独立练习分支。",
            "中间 25 分钟让学员两人一组修改同一段练习文本，合并后一起定位并解决冲突。",
            "最后 10 分钟让每组展示合并结果，并检查工作区是否干净。",
        ),
    ),
    Case(
        "python-repro", "排查协会 Python 项目依赖不一致的问题，制定锁定依赖和验证 CI 可复现性的计划。",
        (
            _source("S1", "uv · Project structure",
                    "https://docs.astral.sh/uv/concepts/projects/layout/#the-lockfile",
                    "`uv.lock` 记录已解析的依赖版本，应该提交到版本控制，团队和 CI 都可使用同一份锁文件。"),
            _source("S2", "uv · Locking and syncing",
                    "https://docs.astral.sh/uv/concepts/projects/sync/#checking-the-lockfile",
                    "CI 用 `uv sync --locked` 同步环境。锁文件缺失或过期时，该命令会报错，便于及时发现依赖声明漂移。"),
        ),
        (ExpectedFact(("uv.lock", "提交"), "S1"), ExpectedFact(("uv sync --locked", "报错"), "S2")),
        steps=(
            "记录出现问题的 Python 与 uv 版本，并对照两台机器的依赖声明和锁文件。",
            "在修复分支上生成并提交锁文件，清理测试用虚拟环境后用锁定模式重新同步。",
            "在 CI 的干净检出中运行同一同步命令和测试，确认锁文件过期时任务会失败。",
        ),
    ),
    Case(
        "git-current-branch", "从 Git 文档中提取只打印当前分支名的命令，加入签到故障排查清单。",
        (_source("S1", "Git · git-branch", "https://git-scm.com/docs/git-branch#Documentation/git-branch.txt---show-current",
                 "`git branch --show-current` 打印当前分支名，分离 HEAD 状态下不输出分支名。"),),
        (ExpectedFact(("git branch --show-current",), "S1"),),
        needs_research=False,
    ),
    Case(
        "pytest-node", "从 pytest 文档中提取只运行 tests/test_demo.py 中 test_demo 函数的命令。",
        (_source("S1", "pytest · How to invoke pytest",
                 "https://docs.pytest.org/en/stable/how-to/usage.html#specifying-which-tests-to-run",
                 "pytest 可用 `文件路径::函数名` 选择单个测试，运行示例函数使用 `pytest tests/test_demo.py::test_demo`。"),),
        (ExpectedFact(("pytest tests/test_demo.py::test_demo",), "S1"),),
        needs_research=False,
    ),
    Case(
        "compose-config", "从 Docker 文档中提取校验 Compose 配置且不打印渲染结果的命令。",
        (_source("S1", "Docker · docker compose config", "https://docs.docker.com/reference/cli/docker/compose/config/",
                 "执行 `docker compose config --quiet` 校验 Compose 配置，省略渲染结果输出。"),),
        (ExpectedFact(("docker compose config --quiet",), "S1"),),
        needs_research=False,
    ),
    Case(
        "actions-read-permission", "给协会只需检出代码的 GitHub Actions 工作流写一条最小权限设置。",
        (_source("S1", "GitHub Actions · Workflow syntax",
                 "https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#permissions",
                 "在工作流或作业的 `permissions` 中声明 `contents: read`，授予 `GITHUB_TOKEN` 仅读取仓库内容权限。"),),
        (ExpectedFact(("permissions", "contents: read"), "S1"),),
    ),
    Case(
        "actions-report-artifact", "设计比赛 CI 报告的留存办法，把每次测试产物暂存七天供队友下载。",
        (_source("S1", "GitHub · upload-artifact", "https://github.com/actions/upload-artifact#retention-period",
                 "使用 `actions/upload-artifact` 上传测试报告，并在 `with` 中设置 `retention-days: 7`，保留七天。"),),
        (ExpectedFact(("actions/upload-artifact", "retention-days: 7"), "S1"),),
    ),
    Case(
        "python-venv", "写一份培训环境初始化建议，避免新学员把依赖直接装进系统 Python。",
        (_source("S1", "Python · venv", "https://docs.python.org/3/library/venv.html#creating-virtual-environments",
                 "使用 `python -m venv .venv` 建立隔离的虚拟环境，再使用该环境的 Python 安装依赖。"),),
        (ExpectedFact(("python -m venv .venv", "隔离"), "S1"),),
    ),
    Case(
        "sqlite-online-backup", "给仍在接受报名的 SQLite 小应用制定在线备份方案。",
        (_source("S1", "Python · sqlite3.Connection.backup", "https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup",
                 "Python 的 `Connection.backup()` 可把 SQLite 数据库备份到另一条连接，即使数据库正被其他客户端访问也能使用。"),),
        (ExpectedFact((".backup(", "连接"), "S1"),),
    ),
    Case(
        "sqlite-wal", "为活动签到应用评估 SQLite WAL，说明读写并行和多写入者的限制。",
        (_source("S1", "SQLite · Write-Ahead Logging", "https://sqlite.org/wal.html#concurrency",
                 "WAL 模式允许读事务与写事务同时进行，但任何时刻只允许一个写入者。"),),
        (ExpectedFact(("读", "写", "同时"), "S1"), ExpectedFact(("一个写入者",), "S1")),
    ),
    Case(
        "jsonl-export", "设计可逐条导入的报名记录交换格式，说明 JSON Lines 的编码和每行结构。",
        (_source("S1", "JSON Lines", "https://jsonlines.org/",
                 "JSON Lines 使用 UTF-8 编码，每行是独立的有效 JSON 值，空行不是记录。"),),
        (ExpectedFact(("utf-8",), "S1"), ExpectedFact(("每行", "json"), "S1")),
    ),
    Case(
        "argparse-modes", "为活动导出 CLI 设计 --summary 与 --details 参数约束，同一次运行只能选一个。",
        (_source("S1", "Python · argparse", "https://docs.python.org/3/library/argparse.html#mutual-exclusion",
                 "用 `add_mutually_exclusive_group()` 把 `--summary` 与 `--details` 放进同一个互斥组，禁止同时传入。"),),
        (ExpectedFact(("add_mutually_exclusive_group", "--summary", "--details"), "S1"),),
    ),
    Case(
        "retry-after", "为比赛公告客户端制定 HTTP 重试时机，说明 Retry-After 的两种取值。",
        (_source("S1", "IETF · RFC 9110 §10.2.3", "https://www.rfc-editor.org/rfc/rfc9110.html#name-retry-after",
                 "`Retry-After` 指示下一次请求前应等待多久，取值是 HTTP 日期或延迟秒数。"),),
        (ExpectedFact(("retry-after", "日期", "秒"), "S1"),),
    ),
    Case(
        "postgres-batch-transaction", "设计协会成员导入事务，要求批处理发现错误时撤销本批尚未提交的修改。",
        (_source("S1", "PostgreSQL · Transactions", "https://www.postgresql.org/docs/current/tutorial-transactions.html",
                 "使用 `BEGIN` 开启事务，验证全部通过后 `COMMIT`，发现错误时用 `ROLLBACK` 撤销尚未提交的修改。"),),
        (ExpectedFact(("begin", "rollback"), "S1"),),
    ),
    Case(
        "sqlite-bind-params", "审查报名表按姓名查找功能，给出在 Python sqlite3 中正确传入姓名的方法。",
        (_source("S1", "Python · sqlite3 placeholders",
                 "https://docs.python.org/3/library/sqlite3.html#how-to-use-placeholders-to-bind-values-in-sql-queries",
                 "把 `?` 占位符写在 SQL 中，再把姓名作为参数序列传给 `execute()`，避免直接拼接到查询字符串。"),),
        (ExpectedFact(("占位符", "参数", "execute"), "S1"),),
    ),
    Case(
        "docker-multi-stage", "优化比赛服务镜像，说明如何把编译产物移到只含运行环境的最终镜像。",
        (_source("S1", "Docker · Multi-stage builds", "https://docs.docker.com/build/building/multi-stage/",
                 "多阶段构建可以用 `COPY --from` 把构建阶段的产物复制到最终镜像，不把编译工具带入运行环境。"),),
        (ExpectedFact(("copy --from", "产物"), "S1"),),
    ),
    Case(
        "k8s-readiness", "为报名服务设计上线检查，容器还没准备好时让 Kubernetes 暂停转发请求。",
        (_source("S1", "Kubernetes · Pod probes", "https://kubernetes.io/docs/concepts/workloads/pods/probes/#readiness-probe",
                 "就绪探针失败时，Pod 会从匹配 Service 的可用端点中移除，暂时停止接收该 Service 的流量。"),),
        (ExpectedFact(("就绪", "端点"), "S1"),),
    ),
    Case(
        "python-csv-newlines", "修复报名 CSV 在不同系统导出时的空行问题，说明 Python 打开 CSV 文件的参数。",
        (_source("S1", "Python · csv.writer", "https://docs.python.org/3/library/csv.html#csv.writer",
                 "使用 `csv.writer` 写文件时传入 `open(..., newline='')` 的结果，把换行的处理交给 csv 模块。"),),
        (ExpectedFact(("csv.writer", "newline=''"), "S1"),),
    ),
    Case(
        "git-untrack-generated", "给协会仓库拟定停止追踪本地生成文件的迁移方案，要求本地文件继续保留。",
        (_source("S1", "Git · gitignore", "https://git-scm.com/docs/gitignore#_notes",
                 "`.gitignore` 不影响已追踪文件。用 `git rm --cached` 从索引中移除该文件并保留工作区副本，再加入忽略规则。"),),
        (ExpectedFact(("git rm --cached", "保留"), "S1"),),
    ),
    Case(
        "otel-http-context", "给协会比赛演示的两个 HTTP 服务设计追踪串联方案，说明需要传播什么。",
        (_source("S1", "OpenTelemetry · Context propagation",
                 "https://opentelemetry.io/docs/concepts/context-propagation/",
                 "出站服务把追踪上下文注入 HTTP `traceparent` 请求头，入站服务提取上下文，让两边的 Span 归入同一条 Trace。"),),
        (ExpectedFact(("traceparent", "上下文"), "S1"),),
    ),
)}


DEMOS = {
    "git-workshop": {"goal": CASES["git-workshop"].goal, "mode": "agent_as_tool"},
    "python-repro": {"goal": CASES["python-repro"].goal, "mode": "handoff"},
}

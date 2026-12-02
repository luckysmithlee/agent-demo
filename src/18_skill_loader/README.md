# 18 协会 Skill Library

`SKILL_INDEX` 列出每个 Skill 的 `name`、`description` 和相对 `path`。`select_skill(request)` 用索引名对应的规则检查任务对象和意图。只有唯一命中时，`load_for_request(request)` 才按索引路径调用 `load_skill(root)`。后者以 UTF-8 读取 `SKILL.md` 并返回 `Skill(name, root, instructions)`，正文缺失时抛出 `FileNotFoundError`。

## 运行

需要 Python 3.10+。从仓库根目录运行以下命令。

```bash
cd src/18_skill_loader
PYTHONPATH=src python -m skill_loader '帮我策划一次 100 人的分享会'
PYTHONPATH=src python -m skill_loader '请审查这个 Python 项目的代码质量'
PYTHONPATH=src python -m skill_loader '解释什么是 TCP'
```

前两条分别读取 `event-planning` 和 `python-project-review`。TCP 请求没有匹配项。没有匹配或同时匹配多个 Skill 时，命令读取零份指令。关键词规则可能漏掉同义表达。接入语义路由时，可以让模型查看名称和描述，返回已知的 Skill 名称或空结果。

## 首批 Skill

| Skill | 负责人角色 |
| --- | --- |
| [event-planning](src/skill_loader/skills/event-planning/SKILL.md) | 活动负责人 |
| [technical-writing](src/skill_loader/skills/technical-writing/SKILL.md) | 技术编辑 |
| [python-project-review](src/skill_loader/skills/python-project-review/SKILL.md) | Python 维护者 |
| [web-project-review](src/skill_loader/skills/web-project-review/SKILL.md) | Web 维护者 |
| [security-check](src/skill_loader/skills/security-check/SKILL.md) | 安全维护者 |
| [contest-preparation](src/skill_loader/skills/contest-preparation/SKILL.md) | 竞赛协调员 |
| [meeting-summary](src/skill_loader/skills/meeting-summary/SKILL.md) | 会议主持人 |
| [new-member-onboarding](src/skill_loader/skills/new-member-onboarding/SKILL.md) | 会员负责人 |

每份 `SKILL.md` 在头部声明 `owner` 和 `version`，并在正文记录变更和对应的正负用例。`owner` 初始填写协会角色，实际采用时由该角色的成员复核。修改任务范围、触发规则或输出约定时，维护者应同步更新版本、变更记录和受影响的用例，再运行测试和 Eval。 [评测用例](evals/cases.jsonl)

## Eval

在实战目录运行。默认使用固定用例执行真实路由与文件加载，并输出逐条结果。

```bash
PYTHONPATH=src python evals/run_eval.py
```

| 指标 | 计算方式 |
| --- | --- |
| `trigger_precision` | 正确加载次数 ÷ 实际加载次数 |
| `trigger_recall` | 正确加载次数 ÷ 应当加载次数 |
| `task_success` | 通过输出检查的答复数 ÷ 有输出检查的用例数 |
| `extra_token_cost` | 相比仅传任务请求，加入选中 Skill 指令后的输入 token 估算增量，报告总数和每轮均值 |

加载了错误的 Skill 同时计作一次误触发和一次漏触发。触发指标分母为零时返回 `0`。token 估算按连续 ASCII 字母、数字或下划线每 4 个字符向上取整，其余非空白字符按 1 个计。没有加载 Skill 的请求，额外开销为 `0`。

`task_success` 用独立标注的 Markdown 章节和任务事实检查实际答复，包含无需 Skill 也应回答的 TCP 用例。章节必须有正文，正文中的事实按不区分大小写的文本匹配，术语别名可用 `|` 分隔。可导出实际任务提示，由选定的 Agent 回答并保存为 `{用例 ID: 答复文本}` 的 JSON，再用同一个 Eval 评分。默认运行时该指标为 `null`。章节和事实检查适合发现回归，覆盖范围以标注为限。

```bash
PYTHONPATH=src python evals/run_eval.py --prompts > /tmp/skill-prompts.json
PYTHONPATH=src python evals/run_eval.py --answers /tmp/skill-answers.json
```

## 测试

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
```

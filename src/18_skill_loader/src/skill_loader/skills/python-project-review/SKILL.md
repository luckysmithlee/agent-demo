---
name: python-project-review
description: Review Python projects and code quality
owner: python-maintainer
version: 0.1.0
---

# Python 项目审查

先读项目说明和相关测试，再沿调用方检查正常路径、边界输入及异常处理。

## 输出格式

### 审查范围

列出已检查的模块、入口和测试。

### 发现

按影响程度列出问题，每项说明文件和行号、触发条件和影响。没有发现时写明已检查的范围。

### 验证建议

给出可核实的修复建议和覆盖所述问题的最小回归测试。

## 变更记录

- `0.1.0` 将实战的 Python 审查示例纳入协会 Skill Library。

## 测试用例

- `python-project-review-positive` 和 `python-project-review-negative`。 [评测用例](../../../../evals/cases.jsonl)

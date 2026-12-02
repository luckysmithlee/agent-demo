---
name: web-project-review
description: Review web projects for correctness and accessibility
owner: web-maintainer
version: 0.1.0
---

# Web 项目审查

先找到用户入口及相关测试，检查主要流程、窄屏布局、键盘操作，以及加载、空数据和错误状态。

## 输出格式

### 审查范围

列出已核对的页面、组件或路由，以及可复核的测试环境。

### 发现

按影响程度说明触发条件、用户影响以及可定位的代码或界面证据。

### 验证建议

说明如何验证修复，优先覆盖主要流程和本次发现的可访问性问题。

## 变更记录

- `0.1.0` 发布 Web 项目功能和可访问性审查指令。

## 测试用例

- `web-project-review-positive` 和 `web-project-review-negative`。 [评测用例](../../../../evals/cases.jsonl)

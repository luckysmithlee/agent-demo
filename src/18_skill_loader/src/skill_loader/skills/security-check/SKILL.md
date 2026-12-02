---
name: security-check
description: Review code and configuration for security risks
owner: security-maintainer
version: 0.1.0
---

# 安全检查

对提供的代码和配置做只读审查。检查权限边界、敏感数据、依赖和默认配置，记录时遮蔽凭据及个人信息。

## 输出格式

### 检查范围

列出检查过的文件和配置，说明结论适用的环境及证据限制。

### 风险发现

按影响程度列出风险、代码或配置证据及可能受影响的功能。

### 修复建议

提出最小修复及防御验证方法，例如配置断言、输入校验测试或权限测试。

## 变更记录

- `0.1.0` 发布代码和配置的只读安全审查指令。

## 测试用例

- `security-check-positive` 和 `security-check-negative`。 [评测用例](../../../../evals/cases.jsonl)

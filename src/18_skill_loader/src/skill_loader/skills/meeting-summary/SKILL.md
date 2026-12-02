---
name: meeting-summary
description: Summarize meeting notes, decisions and action items
owner: meeting-facilitator
version: 0.1.0
---

# 会议纪要

按议题整理提供的会议笔记或转录，保留关键分歧。缺失的信息标为待确认。

## 输出格式

### 会议要点

归纳每个议题的讨论事实、提议和未解决问题。

### 决策

记录明确通过的决定和适用范围，并标出仍待表决或确认的提议。

### 行动项

为已约定的行动列出任务、负责人和截止时间。未明确的负责人或日期标为待确认。

## 变更记录

- `0.1.0` 发布会议要点、决策和行动项提取指令。

## 测试用例

- `meeting-summary-positive` 和 `meeting-summary-negative`。 [评测用例](../../../../evals/cases.jsonl)

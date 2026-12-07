"""从命令行生成的 JSONL 独立诊断，再用答案核对。"""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


LAB = Path(__file__).resolve().parents[1]
KNOWLEDGE_SRC = LAB.parent / "14_association_knowledge" / "src"


class TraceDebugTest(unittest.TestCase):
    def run_lab(self, *args: str) -> str:
        result = subprocess.run(
            [sys.executable, str(LAB / "run_lab.py"), *args],
            env={**os.environ, "PYTHONPATH": str(KNOWLEDGE_SRC)},
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def read_trace(self, jsonl: str, *, status: str, published_count: int) -> list[dict]:
        trace = [json.loads(line) for line in jsonl.splitlines()]
        self.assertGreaterEqual(len(trace), 2)
        self.assertEqual(trace[0]["event"], "run_started")
        self.assertEqual(trace[-1]["event"], "run_finished")
        self.assertEqual(trace[-1]["status"], status)
        self.assertEqual(trace[-1]["published_count"], published_count)
        self.assertEqual([row["seq"] for row in trace], list(range(len(trace))))
        self.assertTrue(trace[0]["run_id"])
        self.assertEqual({row["run_id"] for row in trace}, {trace[0]["run_id"]})
        self.assertTrue(all(row["stage"] for row in trace))
        return trace

    def diagnose(self, trace: list[dict]) -> str:
        """验证故障信号及前后事件，返回唯一符合证据的诊断。"""
        def events(name: str) -> list[dict]:
            return [row for row in trace if row["event"] == name]

        diagnoses = []
        for finished in events("tool_finished"):
            if finished["status"] == "timeout":
                started, = [row for row in events("tool_started") if row["call_id"] == finished["call_id"]]
                self.assertLess(started["seq"], finished["seq"])
                self.assertGreater(finished["timeout_ms"], 0)
                self.assertGreaterEqual(finished["duration_ms"], finished["timeout_ms"])
                self.assertFalse(events("approval_requested"))
                diagnoses.append("tool_timeout")

        for route in events("route_decided"):
            if route["required_capability"] != route["tool_capability"]:
                self.assertTrue(route["selected_tool"])
                self.assertTrue(route["tool_capability"])
                self.assertEqual(route["status"], "mismatch")
                self.assertFalse(events("tool_started"))
                diagnoses.append("wrong_tool")

        for retrieval in events("retrieval_finished"):
            if retrieval["status"] == "ok" and retrieval["hit_count"] == 0:
                self.assertTrue(retrieval["query"])
                self.assertGreater(retrieval["top_k"], 0)
                self.assertFalse(events("route_decided"))
                diagnoses.append("rag_no_result")

        for resolution in events("approval_resolved"):
            if resolution["decision"] == "rejected":
                request, = events("approval_requested")
                self.assertEqual(request["approval_id"], resolution["approval_id"])
                self.assertLess(request["seq"], resolution["seq"])
                self.assertFalse(events("publish_started"))
                diagnoses.append("approval_reject")

        if events("loop_guard"):
            guard, = events("loop_guard")
            requests = events("tool_requested")
            self.assertEqual(guard["max_same_call"], 2)
            self.assertEqual(len(requests), guard["repeat_count"])
            self.assertEqual(guard["repeat_count"], guard["max_same_call"] + 1)
            self.assertEqual([row["turn"] for row in requests], [1, 2, 3])
            self.assertTrue(all(row["tool"] == requests[0]["tool"] for row in requests))
            self.assertTrue(all(row["arguments"] == requests[0]["arguments"] for row in requests))
            starts, finishes = events("tool_started"), events("tool_finished")
            self.assertEqual(len(starts), guard["max_same_call"])
            self.assertEqual([row["call_id"] for row in starts], [row["call_id"] for row in finishes])
            self.assertLess(finishes[-1]["seq"], requests[-1]["seq"])
            self.assertLess(requests[-1]["seq"], guard["seq"])
            self.assertFalse(events("approval_requested"))
            diagnoses.append("loop_detected")

        self.assertEqual(len(diagnoses), 1, diagnoses)
        return diagnoses[0]

    def test_blind_diagnosis(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "blind"
            self.run_lab("blind", str(output))
            files = sorted(output.glob("*.jsonl"))
            self.assertEqual([path.name for path in files], [f"{index:02}.jsonl" for index in range(1, 6)])
            findings = {}
            run_ids = set()
            for path in files:
                with self.subTest(trace=path.name):
                    trace = self.read_trace(path.read_text(encoding="utf-8"), status="failed", published_count=0)
                    run_ids.add(trace[0]["run_id"])
                    self.assertFalse(any(row["event"] == "publish_started" for row in trace))
                    findings[path.name] = self.diagnose(trace)

            self.assertEqual(len(run_ids), 5)
            self.assertCountEqual(findings.values(), [
                "tool_timeout", "wrong_tool", "rag_no_result", "approval_reject", "loop_detected",
            ])
            # 先完成所有盲诊，再读取每个文件对应的注入场景。
            self.assertEqual(findings, json.loads((output / "answers.json").read_text(encoding="utf-8")))

    def test_successful_baseline(self):
        trace = self.read_trace(self.run_lab("run", "baseline"), status="succeeded", published_count=1)
        approved, = [row for row in trace if row["event"] == "approval_resolved"]
        published, = [row for row in trace if row["event"] == "publish_started"]
        self.assertEqual(approved["decision"], "approved")
        self.assertLess(approved["seq"], published["seq"])

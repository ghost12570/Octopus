from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

from SessionManage.ContextManager import ContextConfig, ContextManager
from SessionManage.SessionStorage import (
    load_context_index,
    load_context_state,
    load_history,
    save_history,
)


class ContextManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_directory = Path.cwd()
        os.chdir(self.temporary_directory.name)

    def tearDown(self):
        os.chdir(self.previous_directory)
        self.temporary_directory.cleanup()

    @staticmethod
    def _history(turns=3, size=20):
        history = [{"role": "system", "content": "persistent instruction"}]
        for number in range(turns):
            history.extend(
                [
                    {
                        "role": "user",
                        "content": f"request-{number} " + ("x" * size),
                    },
                    {
                        "role": "assistant",
                        "content": f"answer-{number} " + ("y" * size),
                    },
                ]
            )
        return history

    def test_short_history_keeps_original_messages(self):
        history = self._history(turns=2)
        manager = ContextManager(ContextConfig(max_tokens=10_000, recent_turns=8))

        active = manager.build("short", history)

        self.assertEqual(active, history)
        self.assertEqual(load_context_index("short"), [])

    def test_long_history_is_segmented_and_keeps_protected_tail(self):
        history = self._history(turns=10, size=600)
        manager = ContextManager(
            ContextConfig(
                max_tokens=4_000,
                soft_ratio=0.35,
                hard_ratio=0.55,
                target_ratio=0.70,
                recent_turns=4,
                readback_segments=0,
            )
        )

        active = manager.build("long", history)
        state = load_context_state("long")
        index = load_context_index("long")

        self.assertEqual(active[0], history[0])
        self.assertEqual(active[-2:], history[-2:])
        self.assertTrue(index)
        self.assertIn(state["mode"], {"soft", "strong"})
        self.assertLessEqual(state["active_tokens"], state["target_tokens"])
        for entry in index:
            self.assertTrue(Path(entry["path"]).exists())
            self.assertEqual(len(entry["sha256"]), 64)

    def test_tool_call_and_results_stay_in_same_segment(self):
        history = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "old tool turn"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": "result"},
            {"role": "assistant", "content": "done"},
            {"role": "user", "content": "latest"},
        ]
        manager = ContextManager(
            ContextConfig(max_tokens=2_000, recent_turns=1, readback_segments=0)
        )

        manager.build("tools", history)
        entry = load_context_index("tools")[0]
        lines = Path(entry["path"]).read_text(encoding="utf-8").splitlines()
        segment = [json.loads(line) for line in lines]

        self.assertEqual(segment, history[1:5])
        self.assertEqual(segment[1]["tool_calls"][0]["id"], segment[2]["tool_call_id"])

    def test_summary_failure_uses_deterministic_fallback(self):
        def failing_summarizer(_messages):
            raise RuntimeError("offline")

        history = self._history(turns=3)
        manager = ContextManager(
            ContextConfig(max_tokens=5_000, recent_turns=1),
            summarizer=failing_summarizer,
        )

        manager.build("fallback", history)
        state = load_context_state("fallback")
        index = load_context_index("fallback")

        self.assertTrue(state["summary_degraded"])
        self.assertTrue(all(entry["summary"] for entry in index))
        self.assertTrue(all(entry["summary_degraded"] for entry in index))

    def test_safe_fallback_keeps_system_and_latest_complete_turn(self):
        history = self._history(turns=5, size=900)
        manager = ContextManager(
            ContextConfig(max_tokens=1_200, target_ratio=0.5)
        )

        active = manager.safe_fallback(history)

        self.assertEqual(active[0], history[0])
        self.assertIn("[CONTEXT_FALLBACK]", active[1]["content"])
        self.assertEqual(active[-2:], history[-2:])

    def test_raw_history_remains_fully_recoverable(self):
        history = self._history(turns=6, size=400)
        save_history("recover", history)
        ContextManager(
            ContextConfig(max_tokens=2_000, recent_turns=2, readback_segments=0)
        ).build("recover", history)

        self.assertEqual(load_history("recover"), history)

    def test_history_append_preserves_complete_message_fields(self):
        try:
            from SessionManage.SessionControl import History_append
        except ModuleNotFoundError as exc:
            if exc.name != "openai":
                self.skipTest(f"可选运行时依赖未安装: {exc.name}")
            fake_openai = types.ModuleType("openai")
            fake_openai.OpenAI = type("OpenAI", (), {})
            sys.modules["openai"] = fake_openai
            from SessionManage.SessionControl import History_append
        save_history("append", [{"role": "system", "content": "system"}])
        tool_calls = [
            {
                "id": "call-9",
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path":"a.txt"}'},
            }
        ]

        active = History_append(
            "assistant",
            "",
            "append",
            tool_calls=tool_calls,
            name="worker",
        )
        History_append("tool", "ok", "append", tool_call_id="call-9")
        raw = load_history("append")

        self.assertIsInstance(active, list)
        self.assertEqual(raw[1]["tool_calls"], tool_calls)
        self.assertEqual(raw[1]["name"], "worker")
        self.assertEqual(raw[2]["tool_call_id"], "call-9")

    def test_relevant_segment_is_read_back(self):
        history = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "修改 ContextManager.py 的预算逻辑"},
            {"role": "assistant", "content": "已记录 ContextManager.py"},
            {"role": "user", "content": "普通问题"},
            {"role": "assistant", "content": "普通回答"},
            {"role": "user", "content": "继续检查 ContextManager.py"},
        ]
        manager = ContextManager(
            ContextConfig(max_tokens=8_000, recent_turns=1, readback_segments=1)
        )

        active = manager.build("readback", history)

        self.assertTrue(
            any(
                message.get("role") == "system"
                and "[CONTEXT_READBACK" in str(message.get("content"))
                for message in active
            )
        )
        self.assertTrue(any(message.get("content") == history[1]["content"] for message in active))


if __name__ == "__main__":
    unittest.main()
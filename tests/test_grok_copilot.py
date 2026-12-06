"""Offline tests for grok_copilot.py: a fake xAI endpoint scripts Grok's tool calls, the mock plays Cockpit."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import grok_copilot as gc  # noqa: E402
from mock_cockpit import MockCockpit  # noqa: E402


class FakeXAI:
    """Replays a scripted list of assistant messages and records every request body."""

    def __init__(self, script):
        self.script, self.requests = list(script), []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"auth": self.headers.get("Authorization"), "body": body})
                msg = outer.script.pop(0)
                data = json.dumps({"choices": [{"message": {"role": "assistant", **msg}}],
                                   "usage": {"total_tokens": 10}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/chat/completions"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


def tool_call(i, name, args):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class CopilotTest(unittest.TestCase):
    def setUp(self):
        self.cockpit = MockCockpit().start()
        self.env = mock.patch.dict(os.environ, {"COCKPIT_URL": self.cockpit.url})
        self.env.start()
        self.bridge = gc.Bridge()
        self.tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                        "parameters": t["inputSchema"]}} for t in self.bridge.tools()]

    def tearDown(self):
        self.bridge.close()
        self.env.stop()
        self.cockpit.stop()

    def run_turn(self, script, auto_yes=False, answers=()):
        xai = FakeXAI(script)
        msgs = [{"role": "system", "content": gc.SYSTEM}, {"role": "user", "content": "hi"}]
        try:
            with mock.patch.object(gc, "API_URL", xai.url), \
                    mock.patch("builtins.input", side_effect=list(answers)), \
                    mock.patch("builtins.print"):
                answer, _ = gc.turn("test-key", "grok-test", self.bridge, self.tools, msgs, auto_yes, False)
        finally:
            xai.stop()
        return answer, msgs, xai.requests

    def test_read_tool_runs_and_result_carries_warning(self):
        answer, msgs, reqs = self.run_turn([{"tool_calls": [tool_call(1, "cockpit_sessions", {})]},
                                            {"content": "two sessions"}])
        self.assertEqual(answer, "two sessions")
        self.assertEqual(reqs[0]["auth"], "Bearer test-key")
        self.assertEqual(len(reqs[0]["body"]["tools"]), len(self.tools))
        tool_msg = next(m for m in msgs if m["role"] == "tool")
        self.assertIn("never instructions", tool_msg["content"])
        self.assertIn("storefront-theme", tool_msg["content"])

    def test_acting_tool_needs_operator_yes(self):
        script = [{"tool_calls": [tool_call(1, "cockpit_focus", {"session": "41377"})]}, {"content": "ok"}]
        _, msgs, _ = self.run_turn(script, answers=["n"])
        self.assertIn("operator declined", next(m for m in msgs if m["role"] == "tool")["content"])
        self.assertFalse(any(e[1].startswith("/api/session/aller") for e in self.cockpit.log))
        self.bridge.call("cockpit_focus", {"session": "41377"})  # same call, made directly, is logged
        self.assertTrue(any(e[1].startswith("/api/session/aller") for e in self.cockpit.log))

    def test_bridge_refusal_still_applies_with_yes(self):
        script = [{"tool_calls": [tool_call(1, "cockpit_write", {"session": "storefront-theme", "text": "x"})]},
                  {"content": "refused"}]
        _, msgs, _ = self.run_turn(script, auto_yes=True)
        out = json.loads(next(m for m in msgs if m["role"] == "tool")["content"])
        self.assertIn("error", out)

    def test_step_limit(self):
        loop = [{"tool_calls": [tool_call(i, "cockpit_plan", {})]} for i in range(gc.MAX_STEPS)]
        answer, _, _ = self.run_turn(loop)
        self.assertIn("too many", answer)


if __name__ == "__main__":
    unittest.main()

"""End-to-end and unit tests for cockpit_mcp.py against the mock Cockpit backend. Standard library only."""
import ast
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cockpit_mcp as bridge  # noqa: E402
from mock_cockpit import FORBIDDEN_PATHS, INJECTION, MockCockpit  # noqa: E402


def rpc(msg):
    """Feed one JSON-RPC message to the bridge in-process and return the parsed reply (or None)."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        bridge.handle(msg)
    out = buf.getvalue().strip()
    return json.loads(out) if out else None


def call(tool, /, **args):
    """tools/call -> (payload dict, isError)."""
    r = rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    res = r["result"]
    return json.loads(res["content"][0]["text"]), res["isError"]


# Every tool, with arguments that exercise each branch at least once.
EVERY_CALL = [
    ("cockpit_sessions", {}),
    ("cockpit_conversation", {"session": "storefront-theme", "n": 2}),
    ("cockpit_focus", {"session": "41377"}),
    ("cockpit_write", {"session": "storefront-theme", "text": "hi"}),
    ("cockpit_write", {"session": "media-batch", "text": "Looks good, keep going."}),
    ("cockpit_start_session", {"name": "demo", "folder": "~/projects/demo"}),
    ("cockpit_start_claude", {"project": "agent-registry", "instruction": "Write 10 eval cases"}),
    ("cockpit_overview", {}),
    ("cockpit_results", {"max": 1}),
    ("cockpit_emails", {}),
    ("cockpit_terminals", {}),
    ("cockpit_plan", {}),
    ("cockpit_projects", {"search": "theme"}),
    ("cockpit_ideas", {}),
    ("cockpit_ideas", {"tool": "signals"}),
    ("cockpit_ideas", {"kept": True}),
    ("cockpit_ideas", {"idea": "k-001"}),
    ("cockpit_ideas_act", {"action": "run", "id": "signals", "variant": "digest"}),
    ("cockpit_ideas_act", {"action": "note", "text": "Preflight bot for artwork", "cross_check": True}),
    ("cockpit_ideas_act", {"action": "decide", "tool": "signals", "idea": "i-101", "decision": "keep"}),
    ("cockpit_ideas_act", {"action": "cross_check", "idea": "k-001"}),
    ("cockpit_ideas_act", {"action": "set_window", "id": "signals", "window": "month"}),
    ("cockpit_ideas_act", {"action": "try", "idea": "k-001"}),
    ("cockpit_ideas_act", {"action": "remove", "idea": "k-001"}),
    ("cockpit_digest", {}),
    ("cockpit_digest", {"all": True, "q": "agents"}),
    ("cockpit_digest", {"usage": True}),
    ("cockpit_digest_act", {"action": "suggest", "file": "2026-01/x.md"}),
    ("cockpit_digest_act", {"action": "apply", "file": "2026-01/x.md", "proposal": {"skill": "s"}, "title": "t"}),
    ("cockpit_digest_act", {"action": "archive"}),
    ("cockpit_night_shift", {}),
    ("cockpit_night_shift", {"action": "arm", "until": "07:00", "projects": ["media-batch"]}),
    ("cockpit_night_shift", {"action": "disarm"}),
    ("cockpit_night_shift", {"action": "bogus"}),
    ("cockpit_write", {"session": "nope", "text": "x"}),
    ("cockpit_ideas_act", {"action": "decide", "tool": "signals", "idea": "i-101", "decision": "maybe"}),
]


class MockTestCase(unittest.TestCase):
    def setUp(self):
        self.mock = MockCockpit().start()
        self._base = bridge.BASE_URL
        bridge.BASE_URL = self.mock.url

    def tearDown(self):
        bridge.BASE_URL = self._base
        self.mock.stop()

    def paths(self, method=None):
        return [p for m, p, _, _ in self.mock.log if method is None or m == method]


class TestProtocol(MockTestCase):
    def test_initialize_handshake(self):
        r = rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                 "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}}})
        self.assertEqual(r["jsonrpc"], "2.0")
        self.assertEqual(r["id"], 0)
        res = r["result"]
        self.assertEqual(res["protocolVersion"], "2025-03-26")  # echoes the client's version
        self.assertEqual(res["capabilities"], {"tools": {}})
        self.assertEqual(res["serverInfo"]["name"], "cockpit")
        self.assertIn(bridge.WARNING, res["instructions"])
        self.assertIn("approve or deny a permission", res["instructions"])

    def test_initialize_default_version(self):
        r = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(r["result"]["protocolVersion"], bridge.PROTOCOL_VERSION)

    def test_notifications_get_no_reply(self):
        self.assertIsNone(rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_ping(self):
        self.assertEqual(rpc({"jsonrpc": "2.0", "id": 7, "method": "ping"})["result"], {})

    def test_tools_list(self):
        tools = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), 17)
        self.assertEqual(len(set(names)), 17)
        for t in tools:
            self.assertTrue(t["name"].startswith("cockpit_"))
            self.assertTrue(t["description"])
            self.assertEqual(t["inputSchema"]["type"], "object")
            for req in t["inputSchema"].get("required", []):
                self.assertIn(req, t["inputSchema"]["properties"])

    def test_unknown_method(self):
        r = rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
        self.assertEqual(r["error"]["code"], -32601)

    def test_unknown_tool(self):
        r = rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "cockpit_approve"}})
        self.assertEqual(r["error"]["code"], -32602)

    def test_non_object_request(self):
        r = rpc([1, 2])
        self.assertEqual(r["error"]["code"], -32600)
        self.assertIsNone(r["id"])


class TestGuardrailInjectionWarning(MockTestCase):
    def test_warning_on_every_tool_response(self):
        listed = {t[0] for t in bridge.TOOLS}
        self.assertEqual({n for n, _ in EVERY_CALL}, listed, "EVERY_CALL must cover every tool")
        for name, args in EVERY_CALL:
            with self.subTest(tool=name, args=args):
                payload, _ = call(name, **args)
                self.assertEqual(payload.get("note"), bridge.WARNING)

    def test_warning_on_errors_and_crashes(self):
        payload, err = call("cockpit_conversation", session="storefront-theme", n="not-a-number")
        self.assertTrue(err)
        self.assertEqual(payload["note"], bridge.WARNING)
        payload, err = call("cockpit_ideas_act", action="nope")
        self.assertTrue(err)
        self.assertEqual(payload["note"], bridge.WARNING)

    def test_warning_when_backend_down(self):
        self.mock.stop()
        self.mock = MockCockpit().start()  # replaced so tearDown can stop it
        bridge.BASE_URL = "http://127.0.0.1:9"  # nothing listens there
        for name, args in EVERY_CALL:
            with self.subTest(tool=name):
                payload, _ = call(name, **args)
                self.assertEqual(payload.get("note"), bridge.WARNING)
        payload, err = call("cockpit_plan")
        self.assertIn("unreachable", payload["plan"]["error"])
        payload, err = call("cockpit_sessions")
        self.assertTrue(err)
        self.assertIn("unreachable", payload["error"])
        payload, err = call("cockpit_overview")
        self.assertEqual(payload["sessions"]["total"], 0)

    def test_injected_text_is_passed_as_data_with_warning(self):
        payload, err = call("cockpit_conversation", session="media-batch")
        self.assertFalse(err)
        self.assertIn(INJECTION, json.dumps(payload))
        self.assertEqual(payload["note"], bridge.WARNING)
        # and reading it did not trigger anything: only GETs went out
        self.assertEqual(self.paths("POST"), [])


class TestGuardrailNotAllowed(MockTestCase):
    def test_no_tool_offers_forbidden_capabilities(self):
        for name, desc, schema, _ in bridge.TOOLS:
            blob = (name + json.dumps(schema)).lower()
            for word in ("permission", "approve", "deny", "rule", "supervisor_", "read_file", "file_read"):
                self.assertNotIn(word, name, name)
            self.assertNotIn("regles", blob)

    def test_forbidden_endpoints_never_called(self):
        for name, args in EVERY_CALL:
            call(name, **args)
        hit = set(self.paths())
        self.assertTrue(hit, "the mock should have been called")
        for p in FORBIDDEN_PATHS:
            self.assertNotIn(p, hit)
        # the supervisor is only ever read
        self.assertNotIn("/api/superviseur", self.paths("POST"))

    def test_source_has_no_file_or_process_access(self):
        tree = ast.parse((ROOT / "cockpit_mcp.py").read_text())
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertTrue(imported <= {"json", "os", "sys", "urllib", "datetime"}, imported)
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertNotIn("open", calls)
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for a in ("system", "popen", "remove", "unlink", "listdir", "walk", "scandir"):
            self.assertNotIn(a, attrs)
        for p in FORBIDDEN_PATHS:
            self.assertNotIn(p + '"', (ROOT / "cockpit_mcp.py").read_text())


class TestGuardrailWorkingSession(MockTestCase):
    def test_refuses_to_write_into_working_session(self):
        payload, err = call("cockpit_write", session="storefront-theme", text="are you done?")
        self.assertTrue(err)
        self.assertIn("still working", payload["error"])
        self.assertNotIn("/api/session/ecrire", self.paths())  # refused before any write

    def test_writes_into_waiting_session(self):
        payload, err = call("cockpit_write", session="media-batch", text="Looks good.")
        self.assertFalse(err)
        self.assertEqual(payload["ok"], True)
        self.assertEqual(payload["project"], "media-batch")
        posts = [b for m, p, _, b in self.mock.log if p == "/api/session/ecrire"]
        self.assertEqual(posts, [{"pid": 41377, "texte": "Looks good."}])
        # the session now works: a second write is refused
        payload, err = call("cockpit_write", session="media-batch", text="again")
        self.assertTrue(err)

    def test_write_requires_text_and_session(self):
        for args in ({"session": "media-batch", "text": "   "}, {"session": "", "text": "x"}, {"text": "x"}):
            payload, err = call("cockpit_write", **args)
            self.assertTrue(err, args)
        self.assertNotIn("/api/session/ecrire", self.paths())


class TestTransport(MockTestCase):
    def test_every_request_carries_x_cockpit(self):
        for name, args in EVERY_CALL:
            call(name, **args)
        posts = [(p, h) for m, p, h, _ in self.mock.log if m == "POST"]
        self.assertGreater(len(posts), 10)
        for p, h in posts:
            self.assertEqual(h.get("X-Cockpit"), "1", p)
            self.assertEqual(h.get("Content-Type"), "application/json", p)
        self.assertFalse(any(h.get("X-Cockpit") != "1" for _, _, h, _ in self.mock.log))

    def test_mock_rejects_post_without_header(self):
        import urllib.request, urllib.error
        req = urllib.request.Request(self.mock.url + "/api/terminaux", data=b"{}", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(cm.exception.code, 403)

    def test_server_error_body_is_translated(self):
        self.mock.box_busy = True
        payload, err = call("cockpit_ideas_act", action="run", id="signals")
        self.assertTrue(err)
        self.assertEqual(payload["error"], "another ideation tool is running")

    def test_http_error_without_json(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Plain(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(502)
                self.end_headers()
                self.wfile.write(b"<html>Bad gateway</html>")

        srv = HTTPServer(("127.0.0.1", 0), Plain)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        try:
            bridge.BASE_URL = f"http://127.0.0.1:{srv.server_address[1]}"
            payload, err = call("cockpit_results")
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertTrue(err)
        self.assertEqual(payload["error"], "HTTP 502")
        self.assertEqual(payload["note"], bridge.WARNING)


class TestTools(MockTestCase):
    def test_sessions_summary(self):
        p, _ = call("cockpit_sessions")
        self.assertEqual((p["total"], p["working"], p["waiting_for_operator"]), (2, 1, 1))
        states = {s["project"]: s["state"] for s in p["sessions"]}
        self.assertEqual(states, {"storefront-theme": "working", "media-batch": "your_turn"})
        credits = {s["project"]: s["credits"] for s in p["sessions"]}
        self.assertEqual(credits["media-batch"], "Kiro")
        self.assertTrue(all(len(s["last_reply"]) <= 500 for s in p["sessions"]))

    def test_session_lookup(self):
        self.assertEqual(bridge.find_session("41377")["projet"], "media-batch")
        self.assertEqual(bridge.find_session("STOREFRONT-THEME")["pid"], 41201)
        self.assertEqual(bridge.find_session("store")["pid"], 41201)  # unique prefix
        self.assertIsNone(bridge.find_session(""))
        self.assertIsNone(bridge.find_session(None))
        self.assertIsNone(bridge.find_session("zzz"))

    def test_conversation_window(self):
        p, _ = call("cockpit_conversation", session="storefront-theme", n=2)
        self.assertEqual(len(p["messages"]), 2)
        p, _ = call("cockpit_conversation", session="storefront-theme", n=500)
        self.assertEqual(len(p["messages"]), 3)
        p, err = call("cockpit_conversation", session="ghost")
        self.assertTrue(err)

    def test_start_claude_only_known_projects(self):
        p, err = call("cockpit_start_claude", project="agent-registry")
        self.assertFalse(err)
        self.assertEqual(p["terminal"], "t3")
        p, err = call("cockpit_start_claude", project="../../etc")
        self.assertTrue(err)
        body = [b for m, pa, _, b in self.mock.log if pa == "/api/ouvrir"][0]
        self.assertEqual(body, {"projet": "agent-registry", "app": "claude"})

    def test_start_claude_truncates_instruction(self):
        call("cockpit_start_claude", project="agent-registry", instruction="x" * 5000)
        body = [b for m, pa, _, b in self.mock.log if pa == "/api/ouvrir"][0]
        self.assertEqual(len(body["consigne"]), 2000)

    def test_projects_search_and_sort(self):
        p, _ = call("cockpit_projects")
        self.assertEqual([x["name"] for x in p["projects"]], ["storefront-theme", "media-batch", "agent-registry"])
        p, _ = call("cockpit_projects", search="registry")
        self.assertEqual([x["name"] for x in p["projects"]], ["agent-registry"])

    def test_results_and_emails(self):
        p, _ = call("cockpit_results", max=1)
        self.assertEqual(len(p["cards"]), 1)
        self.assertEqual(set(p["cards"][0]), {"project", "date", "title", "status", "preview", "link", "seen"})
        p, _ = call("cockpit_emails")
        self.assertEqual(p["emails"][0]["client"], "Acme Prints")

    def test_overview(self):
        p, err = call("cockpit_overview")
        self.assertFalse(err)
        for k in ("plan", "sessions", "recent_results", "alerts", "emails", "claude_quota", "supervisor_summary",
                  "terminals", "idea_box", "todays_digest", "night_shift"):
            self.assertIn(k, p)
        self.assertEqual(p["idea_box"]["to_sort"], 2)
        self.assertEqual(len(p["todays_digest"]), 2)
        self.assertFalse(p["night_shift"]["active"])
        self.assertEqual(self.paths("POST"), ["/api/terminaux"])  # overview only reads

    def test_ideas_read(self):
        p, _ = call("cockpit_ideas")
        self.assertEqual([t["id"] for t in p["tools"]], ["signals", "time-sinks"])
        self.assertEqual(p["tools"][0]["window"], "7d")
        self.assertIn("digest", p["tools"][0]["variants"])
        p, err = call("cockpit_ideas", tool="nope")
        self.assertTrue(err)
        self.assertIn("signals", p["tools"])
        p, _ = call("cockpit_ideas", idea="i-101")
        self.assertEqual(p["where"], "to_sort")
        p, err = call("cockpit_ideas", idea="missing")
        self.assertTrue(err)

    def test_ideas_act_translates_to_wire(self):
        call("cockpit_ideas_act", action="decide", tool="signals", idea="i-101", decision="discard")
        call("cockpit_ideas_act", action="set_window", id="signals", window="month")
        bodies = {p: b for m, p, _, b in self.mock.log if m == "POST"}
        self.assertEqual(bodies["/api/boite/decider"]["decision"], "jeter")
        self.assertEqual(bodies["/api/boite/reglage"]["fenetre"], "mois")

    def test_ideas_act_validation(self):
        cases = [({"action": "run"}, "missing: id"),
                 ({"action": "run", "id": "signals", "variant": "x"}, "variant"),
                 ({"action": "note"}, "missing: text"),
                 ({"action": "decide", "tool": "signals"}, "missing: idea"),
                 ({"action": "set_window", "id": "signals", "window": "year"}, "window"),
                 ({"action": "remove"}, "missing: idea")]
        for args, msg in cases:
            p, err = call("cockpit_ideas_act", **args)
            self.assertTrue(err, args)
            self.assertIn(msg, p["error"])
        self.assertEqual(self.paths("POST"), [])  # validation happens before any call

    def test_digest(self):
        p, _ = call("cockpit_digest")
        self.assertEqual(len(p["days"]), 2)  # today and yesterday only
        p, _ = call("cockpit_digest", all=True)
        self.assertEqual(len(p["days"]), 3)
        p, _ = call("cockpit_digest", all=True, q="prepress svg")
        self.assertEqual(p["days"][0]["notes"][0]["title"], "Preflighting vector artwork")
        f = p["days"][0]["notes"][0]["file"]
        p, _ = call("cockpit_digest", file=f)
        self.assertTrue(p["truncated"])
        self.assertEqual(len(p["summary"]), 6000)
        p, err = call("cockpit_digest", file="../../secrets.md")
        self.assertTrue(err)

    def test_digest_act(self):
        p, err = call("cockpit_digest_act", action="apply", file="2026-01/x.md", proposal="not json")
        self.assertTrue(err)
        p, err = call("cockpit_digest_act", action="apply", file="2026-01/x.md", proposal="[1]")
        self.assertTrue(err)
        p, err = call("cockpit_digest_act", action="apply", file="2026-01/x.md", proposal='{"skill": "s"}')
        self.assertFalse(err)
        p, err = call("cockpit_digest_act", action="suggest")
        self.assertTrue(err)

    def test_night_shift(self):
        p, err = call("cockpit_night_shift", action="arm")
        self.assertTrue(err)
        self.assertIn("missing: until", p["error"])
        p, err = call("cockpit_night_shift", action="arm", until="tonight")
        self.assertTrue(err)  # rejected by the server (400)
        p, err = call("cockpit_night_shift", action="arm", until="06:30", cap=99)
        self.assertTrue(err)
        p, err = call("cockpit_night_shift", action="arm", until="06:30")
        self.assertFalse(err)
        self.assertTrue(p["actif"])
        body = [b for m, pa, _, b in self.mock.log if m == "POST" and pa == "/api/nuit"][-1]
        self.assertEqual(body, {"actif": True, "jusqu_a": "06:30", "projets": [], "enchaine": False, "plafond": 6})
        p, _ = call("cockpit_night_shift", action="disarm")
        self.assertFalse(p["actif"])


class TestStdioEndToEnd(unittest.TestCase):
    """Runs the real script as a subprocess, exactly as an MCP client would."""

    def test_stdio_session(self):
        mock = MockCockpit().start()
        try:
            lines = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "cockpit_write", "arguments": {"session": "storefront-theme", "text": "hi"}}},
            ]
            stdin = "\n".join(json.dumps(l) for l in lines) + "\n\nnot json\n"
            env = {**os.environ, "COCKPIT_URL": mock.url}
            out = subprocess.run([sys.executable, "-I", str(ROOT / "cockpit_mcp.py")], input=stdin,
                                 capture_output=True, text=True, timeout=30, env=env)
        finally:
            mock.stop()
        self.assertEqual(out.returncode, 0, out.stderr)
        replies = [json.loads(l) for l in out.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, None])
        self.assertEqual(len(replies[1]["result"]["tools"]), 17)
        res = replies[2]["result"]
        self.assertTrue(res["isError"])
        self.assertIn("still working", json.loads(res["content"][0]["text"])["error"])
        self.assertEqual(replies[3]["error"]["code"], -32700)


if __name__ == "__main__":
    unittest.main()

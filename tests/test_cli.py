"""Exercise the installed official CLI over loopback. No real keys or model calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HELPER = Path(__file__).resolve().parents[1] / "dsh_task.py"


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "messages" not in payload:
            self.send_error(404)
            return
        history = json.dumps(payload["messages"], ensure_ascii=False)
        remembered = "样本-417" in history and "保存完毕-583" in history
        self.server.observed.append((payload["model"], payload.get("thinking", {}).get("type"),
                                     payload.get("output_config", {}).get("effort"), remembered,
                                     "dsh_session_log" in payload))
        text = "已恢复-OK" if remembered else "保存完毕-583"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events = [
            dict(type="message_start", message=dict(id="msg_sample", type="message",
                 role="assistant", content=[], model=payload["model"], stop_reason=None,
                 stop_sequence=None, usage=dict(input_tokens=20, output_tokens=1))),
            dict(type="content_block_start", index=0, content_block=dict(type="text", text="")),
            dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text=text)),
            dict(type="content_block_stop", index=0),
            dict(type="message_delta", delta=dict(stop_reason="end_turn", stop_sequence=None),
                 usage=dict(output_tokens=12)),
            dict(type="message_stop"),
        ]
        for event in events:
            data = "event: " + event["type"] + "\ndata: " + json.dumps(event, ensure_ascii=False)
            self.wfile.write((data + "\n\n").encode())


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="codex-call-dsh-", dir=os.getcwd())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "工作 目录"
        self.project.mkdir()
        self.home = self.root / "profile"
        self.home.mkdir()
        allowed = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "OS",
                   "USERNAME", "USERDOMAIN", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
                   "PROCESSOR_ARCHITECTURE", "SYSTEMDRIVE", "CODEX_DSH_BIN", "CODEX_DSH_PREFIX"}
        self.env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        self.env.update(USERPROFILE=str(self.home), HOME=str(self.home),
                        APPDATA=str(self.home / "roam"), LOCALAPPDATA=str(self.home / "local"),
                        PYTHONUTF8="1", DEEPSEEK_API_KEY="test-only", NO_PROXY="127.0.0.1",
                        DSH_PRIMARY_RUNTIME="", DSH_RESOURCE_CACHE=str(self.root / "cache"))
        for name in ("APPDATA", "LOCALAPPDATA"):
            Path(self.env[name]).mkdir()

    def call(self, *args, text="", ok=True, project=None):
        result = subprocess.run([sys.executable, "-B", str(HELPER), *args], cwd=project or self.project,
                                env=self.env, input=text, capture_output=True,
                                encoding="utf-8", timeout=90)
        self.assertEqual(result.returncode == 0, ok, (args, result.stdout, result.stderr))
        return result.stdout + result.stderr

    def test_copy_validation(self):
        old = self.home / ".dsh-codex"
        data = old / "sessions" / "a"
        data.mkdir(parents=True)
        (data / "test.bin").write_bytes(b"\x00\x01")
        (old / ".env").write_text("TEST=true")
        new = self.root / "history"
        self.call("configure", "--history-dir", str(new))
        self.assertEqual((new / "sessions/a/test.bin").read_bytes(), b"\x00\x01")
        self.assertTrue((data / "test.bin").exists())
        self.assertFalse((new / ".env").exists())
        self.call("configure", "--history-dir", str(new / "inside"), ok=False)
        self.call("configure", "--history-dir", str(old), ok=False)
        self.assertIn(str(new), self.call("list"))
        offline = self.root / "offline"
        new.rename(offline)
        for args in (("list",), ("show", "task"), ("history", "task")):
            self.assertIn("历史目录不可用", self.call(*args, ok=False))
        offline.rename(new)

    @unittest.skipUnless(os.environ.get("TEST_DSH_CLI") == "1", "opt in to the local DSH test")
    def test_cli(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        server.observed = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.env["DEEPSEEK_BASE_URL"] = f"http://127.0.0.1:{server.server_port}/anthropic"
        original, moved = self.root / "history", self.root / "新历史"
        self.call("configure", "--history-dir", str(original))
        self.assertNotIn("保存完毕", self.call("start", "sample", "--quiet", text="记录样本-417"))
        first = next(original.glob("codex-tasks/*/task-sample/run-*.json"))
        session = json.loads(first.read_text(encoding="utf8"))["sessionId"]
        self.assertIn("保存完毕-583", self.call("show", "sample"))
        self.call("note", "sample", "--status", "paused", text="保留一条摘要")
        self.call("configure", "--history-dir", str(moved))
        self.assertTrue(first.exists())
        self.assertIn("保留一条摘要", self.call("history", "sample"))
        self.assertIn(session, self.call("discover"))
        self.assertIn("已恢复-OK", self.call("resume", "sample", text="上次的编号是什么？"))
        self.assertIn(session, self.call("show", "sample"))
        self.call("note", "sample", "--status", "takeover", text="由 Codex 收尾")
        count = len(server.observed)
        self.call("resume", "sample", text="防止反复派单", ok=False)
        self.call("start", "sample", text="重复的任务名", ok=False)
        self.call("resume", "sample", text="错误的目录", ok=False, project=self.root)
        self.assertEqual(len(server.observed), count)
        print("Observed requests (model, thinking, effort, history, extra log):", server.observed)
        for remembered in (False, True):
            self.assertIn(("deepseek-flash", "enabled", "max", remembered, False), server.observed)


if __name__ == "__main__":
    unittest.main()

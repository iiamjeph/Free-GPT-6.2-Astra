"""End-to-end checks that talk to folder_link.py over stdin/stdout."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "folder_link.py"
CMD = [sys.executable, "-I", "-S", str(SCRIPT)]


class StdioClient:
    def __init__(self, root, writable=False):
        argv = [*CMD, "--root", str(root)] + (["--write"] if writable else [])
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0)
        self.seq = 0

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)
        self.proc.stdout.close()
        self.proc.stderr.close()

    def read_line(self):
        ready, _, _ = select.select([self.proc.stdout], [], [], 5)
        if not ready:
            raise AssertionError("No reply from server")
        raw = self.proc.stdout.readline()
        if not raw:
            raise AssertionError(self.proc.stderr.read().decode())
        return json.loads(raw)

    def rpc(self, method, params=None, notification=False):
        self.seq += 1
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            msg["id"] = self.seq
        self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        if notification:
            return None
        reply = self.read_line()
        assert reply["id"] == self.seq
        return reply

    def handshake(self):
        reply = self.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                        "clientInfo": {"name": "tests", "version": "1"}})
        assert reply["result"]["protocolVersion"] == "2025-11-25"
        self.rpc("notifications/initialized", notification=True)
        return self

    def call(self, tool, **arguments):
        return self.rpc("tools/call", {"name": tool, "arguments": arguments})

    def call_ok(self, tool, **arguments):
        result = self.call(tool, **arguments)["result"]
        assert not result["isError"], result
        return json.loads(result["content"][0]["text"])


class FolderLinkChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.file = self.root / "sample.py"
        self.file.write_bytes(b"pass\n")

    def client(self, writable=False):
        c = StdioClient(self.root, writable)
        self.addCleanup(c.close)
        return c

    def assert_tool_error(self, reply):
        self.assertTrue(reply["result"]["isError"], reply)

    def test_handshake_required_and_ping(self):
        c = self.client()
        self.assertIn("error", c.rpc("tools/list"))
        c.handshake()
        self.assertEqual(c.rpc("ping")["result"], {})
        self.assertIn("error", c.rpc("shell"))

    def test_default_is_read_only(self):
        c = self.client().handshake()
        names = [t["name"] for t in c.rpc("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["list_directory", "read_file"])
        for tool in ("create_file", "replace_file", "delete_file", "execute"):
            self.assertIn("error", c.call(tool, path="sample.py", text="changed"))
        self.assertEqual(self.file.read_bytes(), b"pass\n")

    def test_create_and_replace(self):
        c = self.client(True).handshake()
        self.file.chmod(0o640)
        before = c.call_ok("read_file", path="sample.py")
        self.assertEqual(before["text"], "pass\n")
        self.assertEqual(before["sha256"], hashlib.sha256(self.file.read_bytes()).hexdigest())
        after = c.call_ok("replace_file", path="sample.py", text="hi 🌳\r\n",
                          expected_sha256=before["sha256"])
        self.assertEqual(self.file.read_bytes(), "hi 🌳\r\n".encode())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o640)
        self.assertEqual(after["sha256"], hashlib.sha256(self.file.read_bytes()).hexdigest())

        (self.root / "docs").mkdir()
        c.call_ok("create_file", path="docs/Note.md", text="new")
        self.assertEqual(c.call_ok("list_directory", path="docs")["entries"],
                         [{"path": "docs/Note.md", "type": "file"}])
        self.assertEqual((self.root / "docs/Note.md").stat().st_mode & 0o777, 0o600)
        self.assert_tool_error(c.call("create_file", path="docs/Note.md", text="overwrite"))
        self.assertEqual((self.root / "docs/Note.md").read_text(), "new")
        self.assertFalse(list(self.root.rglob(".folderlink-*")))

    def test_stale_hash_and_busy_lock(self):
        c = self.client(True).handshake()
        sha = c.call_ok("read_file", path="sample.py")["sha256"]
        self.file.write_text("human edit")
        self.assert_tool_error(c.call("replace_file", path="sample.py", text="bad", expected_sha256=sha))
        self.assertEqual(self.file.read_text(), "human edit")

        lock = os.open(self.root, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            fresh = c.call_ok("read_file", path="sample.py")["sha256"]
            self.assert_tool_error(c.call("replace_file", path="sample.py", text="x", expected_sha256=fresh))
        finally:
            os.close(lock)
        self.assertEqual(self.file.read_text(), "human edit")

    def test_bad_arguments(self):
        c = self.client(True).handshake()
        self.assertIn("error", c.call("read_file"))
        self.assertIn("error", c.call("read_file", path=5))
        self.assertIn("error", c.call("read_file", path="sample.py", extra="x"))
        self.assertIn("error", c.call("no_such_tool", path="sample.py"))
        self.assert_tool_error(c.call("replace_file", path="sample.py", text="x", expected_sha256="abc"))

    def test_paths_and_private_names(self):
        c = self.client(True).handshake()
        outside = self.base / "outside.md"
        outside.write_text("outside")
        blocked = ["../outside.md", "/etc/passwd", ".env", "secrets/a.txt", "id_rsa.txt",
                   "token.txt", "a\\b.txt", "node_modules/x.js", "AGENTS.md", "image.png",
                   "dir/../../outside.md", "a/./b.txt"]
        for p in blocked:
            with self.subTest(path=p):
                self.assert_tool_error(c.call("read_file", path=p))
                self.assert_tool_error(c.call("create_file", path=p, text="x"))
        self.assertEqual(outside.read_text(), "outside")

    def test_links_pipes_and_special_files(self):
        c = self.client(True).handshake()
        outside = self.base / "outside.md"
        outside.write_text("outside")
        (self.root / "sym.md").symlink_to(outside)
        os.link(self.file, self.root / "hard.py")
        os.mkfifo(self.root / "pipe.txt")
        (self.root / "linked_dir").symlink_to(self.base)
        for p in ("sym.md", "hard.py", "pipe.txt", "linked_dir/outside.md"):
            with self.subTest(path=p):
                self.assert_tool_error(c.call("read_file", path=p))
        self.assert_tool_error(c.call("create_file", path="sym.md", text="x"))
        self.assertEqual(outside.read_text(), "outside")
        listed = [e["path"] for e in c.call_ok("list_directory")["entries"]]
        self.assertNotIn("sym.md", listed)
        self.assertNotIn("pipe.txt", listed)

    def test_content_rules(self):
        c = self.client(True).handshake()
        for data in (b"abc\x00", b"\xff", b"a" * 65537, b"API_KEY=example", b"-----BEGIN PRIVATE KEY-----"):
            self.file.write_bytes(data)
            self.assert_tool_error(c.call("read_file", path="sample.py"))
        for text in ["\x00", "🗂" * 16385, "a" * 65537, "token = example", "\ud800"]:
            self.assert_tool_error(c.call("create_file", path="bad.txt", text=text))
        self.assertFalse((self.root / "bad.txt").exists())
        c.call_ok("create_file", path="limit.txt", text="a" * 65536)

    def test_broken_input_lines(self):
        c = self.client()
        for line in (b'{"id":1,"id":2}', b"{", b"\xff", b"[]"):
            c.proc.stdin.write(line + b"\n")
            self.assertIn("error", c.read_line())
        c.handshake()
        c.proc.stdin.write(b"x" * (1024 * 1024 + 1))
        self.assertIn("error", c.read_line())
        c.proc.wait(timeout=5)

    def test_root_must_be_safe(self):
        link = self.base / "link"
        link.symlink_to(self.root)
        for root in (link, "/", "/tmp", ".", self.base / "missing", Path.home()):
            with self.subTest(root=root):
                done = subprocess.run([*CMD, "--root", str(root)], capture_output=True, timeout=5)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, b"")

    def test_listing_cap(self):
        for n in range(256):
            (self.root / f"{n}.md").touch()
        c = self.client().handshake()
        self.assert_tool_error(c.call("list_directory"))


if __name__ == "__main__":
    unittest.main()

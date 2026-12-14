"""Exercise S4 in Windows Edge with synthetic devices and a loopback-only fake store."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest

HERE = Path(__file__).resolve().parent


class Store(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", '"test"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_PUT(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/results" and self.server.reject_results:
            return self.send(503)
        self.server.saved[self.path] = data
        self.send(200)

    def do_GET(self):
        if self.path == "/list":
            size = len(self.server.saved["/part"])
            return self.send(200, (
                f"<ListPartsResult><Part><PartNumber>1</PartNumber><Size>{size}</Size>"
                "<ETag>&#34;test&#34;</ETag></Part></ListPartsResult>"
            ).encode())
        self.send(200, self.server.saved[self.path])

    def do_HEAD(self):
        self.send(200, self.server.saved[self.path])

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path != "/complete" or b'<ETag>"test"</ETag>' not in data:
            return self.send(400)
        self.send(200, b"<CompleteMultipartUploadResult/>")


class Desktop(unittest.TestCase):
    def command(self, *args, ok=True):
        result = subprocess.run(["pwsh", "-NoProfile", "-File", *args], cwd=self.root,
                                capture_output=True, timeout=60, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_record_and_read_back(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for file in ("run-s4.ps1", "fetch-object.ps1", "server-nocreds.mjs", "public/autorun.html"):
            (self.root / file).parent.mkdir(exist_ok=True)
            shutil.copyfile(HERE / file, self.root / file)
        shutil.copyfile(HERE.parent / "dropin/public/recorder.js", self.root / "public/recorder.js")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Store)
        server.saved = {}
        server.reject_results = False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = f"http://127.0.0.1:{server.server_port}"
        urls = dict(key="test.webm", uploadId="synthetic-local-test", parts={"1": host + "/part"},
                    list=host + "/list", complete=host + "/complete", head=host + "/part", get=host + "/part",
                    resultsKey="test.results.json", resultsPut=host + "/results", resultsGet=host + "/results",
                    expiresAt=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        (self.root / "urls.json").write_text(json.dumps(urls), encoding="utf-8")

        def record(ok):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = str(sock.getsockname()[1])
            return self.command("run-s4.ps1", "-Mode", "record", "-ProxyParts", "-Dur", "3",
                                "-TimeoutSec", "20", "-Node", shutil.which("node"), "-Port", port, ok=ok)

        self.assertIn("done ok=True", record(True))
        self.assertIn("Verified recording and report", self.command("fetch-object.ps1"))
        original = server.saved["/part"]
        server.saved["/part"] = bytes([original[0] ^ 1]) + original[1:]
        self.assertIn("does not match", self.command("fetch-object.ps1", ok=False))
        server.reject_results = True
        self.assertIn("S4 autorun failed", record(False))
        summary = json.loads((self.root / "out/autorun-record.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["completeOk"])
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["exportResults"]["bucketPut"], 503)


if __name__ == "__main__":
    unittest.main()

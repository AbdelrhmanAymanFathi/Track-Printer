import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from urllib.parse import quote, urlencode

import app


class CaptureEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_files = app.FILES
        self.old_port = app.PORT
        app.FILES = self.temp_dir.name
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Web)
        app.PORT = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        app.FILES = self.old_files
        app.PORT = self.old_port
        self.temp_dir.cleanup()

    def test_windows_spool_capture_preserves_account_and_downloadable_stream(self):
        query = urlencode({
            "at": "2026-12-17T12:15:00",
            "pc": "PRINT-SERVER",
            "user": r"EXAMPLE\PrintUser",
            "doc": "تقرير.pdf.spl",
            "format": "spl",
        })
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}/capture?{query}",
            data=b"windows-spool-bytes",
            method="POST",
            headers={"Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)

        entries = app.archive()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["user"], r"EXAMPLE\PrintUser")
        self.assertEqual(entries[0]["doc"], "تقرير.pdf")
        self.assertTrue(entries[0]["file"].endswith(".spl"))
        self.assertEqual(app.match(r"EXAMPLE\PrintUser", "تقرير.pdf", entries), entries)
        self.assertIn("تنزيل", app.links(entries))
        self.assertNotIn("action-view", app.links(entries))
        with open(os.path.join(self.temp_dir.name, entries[0]["file"]), "rb") as stream:
            self.assertEqual(stream.read(), b"windows-spool-bytes")
        download_url = (
            f"http://127.0.0.1:{self.server.server_port}/download/"
            f"{quote(entries[0]['file'])}"
        )
        with urllib.request.urlopen(download_url) as response:
            self.assertEqual(response.read(), b"windows-spool-bytes")
            self.assertIn("filename*=UTF-8''", response.headers["Content-Disposition"])

    def test_company_logo_is_served_locally(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}/assets/delton-logo.png"
        )
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertTrue(response.read().startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()

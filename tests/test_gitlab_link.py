"""GitLab connector tests using an in-process fake GitLab server.

No network, no real credentials and no repository clone are needed.  The fake
server checks the ``PRIVATE-TOKEN`` header, serves one tar.gz snapshot and
returns the API shapes the application expects.
"""

from __future__ import annotations

import io
import json
import os
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PACK_PARSER_NO_RESTORE"] = "1"

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from packparser.ui.code_panel import CodePanel
except ImportError:  # pragma: no cover - optional UI dependency
    QApplication = None
    QSettings = None
    CodePanel = None

from packparser.gitlab_link import (
    GITLAB_SETTING_REMEMBER,
    GitLabClient,
    GitLabError,
    connect_gitlab,
    load_gitlab_prefs,
    normalize_gitlab_url,
    save_gitlab_prefs,
)

TOKEN = "glpat-test-token-1234567890"
PROJECT = {
    "id": 42,
    "name": "demo",
    "path_with_namespace": "group/demo",
    "web_url": "https://gitlab.example.invalid/group/demo",
    "default_branch": "main",
}
COMMIT = {
    "id": "a" * 40,
    "short_id": "aaaaaaa",
    "title": "Add AEB trigger and inhibit",
    "author_name": "Test User",
    "committed_date": "2026-09-10T11:00:00+00:00",
}
SOURCE = (
    "\n".join(
        [
            "bool aeb_trigger(AebInput *in) {",
            "  if (in->ttc_s < 1.2 && in->aeb_enable) return true;",
            "  return false;",
            "}",
            "bool aeb_inhibit(AebInput *in) {",
            "  if (in->driver_brake > 0.2) return true;",
            "  return false;",
            "}",
            "",
        ]
    )
)


def _archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        data = SOURCE.encode()
        info = tarfile.TarInfo("demo-aaaaaaa/src/aeb.c")
        info.size = len(data)
        info.mtime = 0
        tar.addfile(info, io.BytesIO(data))
        readme = b"demo\n"
        info = tarfile.TarInfo("demo-aaaaaaa/README.md")
        info.size = len(readme)
        info.mtime = 0
        tar.addfile(info, io.BytesIO(readme))
    return buffer.getvalue()


class FakeGitLab(BaseHTTPRequestHandler):
    archive_bytes = _archive()

    def log_message(self, *_args):  # keep test output quiet
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.headers.get("PRIVATE-TOKEN") != TOKEN:
            self._send_json(401, {"message": "401 Unauthorized"})
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        query = urllib.parse.parse_qs(parsed.query)
        if path == "/api/v4/user":
            self._send_json(200, {"id": 7, "username": "tester", "name": "Test User"})
        elif path == "/api/v4/projects":
            self._send_json(200, [PROJECT])
        elif path == "/api/v4/projects/group/demo":
            self._send_json(200, PROJECT)
        elif path == "/api/v4/projects/42/repository/branches":
            self._send_json(200, [{
                "name": "main", "commit": COMMIT,
            }])
        elif path == "/api/v4/projects/42/repository/tags":
            self._send_json(200, [])
        elif path == "/api/v4/projects/42/repository/commits":
            self._send_json(200, [COMMIT])
        elif path.startswith("/api/v4/projects/42/repository/commits/"):
            self._send_json(200, COMMIT)
        elif path == "/api/v4/projects/42/repository/tree":
            self._send_json(200, [{
                "id": "x", "name": "aeb.c", "type": "blob",
                "path": "src/aeb.c", "mode": "100644",
            }])
        elif path == "/api/v4/projects/42/repository/archive.tar.gz":
            body = self.archive_bytes
            self.send_response(200)
            self.send_header("Content-Type", "application/x-gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif "/repository/files/" in path and path.endswith("/raw"):
            body = SOURCE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/v4/projects/42/search":
            self._send_json(404, {"message": "404 Not Found"})
        else:
            self._send_json(404, {"message": "unexpected path " + path})


class FakeSettings:
    def __init__(self):
        self.values = {}
        self.removed = []

    def value(self, key, default=None, type=None):  # noqa: A002
        value = self.values.get(key, default)
        if type is bool:
            return bool(value)
        if type is str:
            return str(value) if value is not None else default
        return value

    def setValue(self, key, value):  # noqa: N802
        self.values[key] = value

    def remove(self, key):
        self.removed.append(key)
        self.values.pop(key, None)

    def sync(self):
        pass


class FakeMF4:
    """Small MF4-like object exposing the signal API used by evidence()."""

    def __init__(self):
        self._signals = {
            "AEB_Trigger": ([0.0, 1.0, 2.0], [0.0, 1.0, 1.0]),
            "AEB_Inhibit": ([0.0, 1.0, 2.0], [0.0, 0.0, 0.0]),
            "VehSpd": ([0.0, 1.0, 2.0], [10.0, 10.0, 10.0]),
        }

    def signal_names(self):
        return list(self._signals)

    def signal(self, name):
        return self._signals[name]


class GitLabConnectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitLab)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_url_normalisation(self):
        web, api = normalize_gitlab_url("gitlab.example.com/")
        self.assertEqual(web, "https://gitlab.example.com")
        self.assertEqual(api, "https://gitlab.example.com/api/v4")
        web, api = normalize_gitlab_url("https://host.example/sub/api/v4/")
        self.assertEqual(web, "https://host.example/sub")
        self.assertEqual(api, "https://host.example/sub/api/v4")
        with self.assertRaises(GitLabError):
            normalize_gitlab_url("https://user:secret@host.example")

    def test_wrong_token_fails_without_echoing_it(self):
        client = GitLabClient(self.base, "this-token-is-wrong", timeout=5)
        with self.assertRaises(GitLabError) as caught:
            client.current_user()
        text = str(caught.exception)
        self.assertIn("401", text)
        self.assertNotIn("this-token-is-wrong", text)

    def test_ssh_address_points_to_local_folder(self):
        with self.assertRaises(GitLabError) as caught:
            GitLabClient("ssh://git@gitlab.example.invalid/group/demo.git", TOKEN)
        self.assertIn("Local folder", str(caught.exception))

    def test_project_commit_archive_and_evidence(self):
        project = connect_gitlab(
            self.base, TOKEN, "group/demo", "main", username="tester", timeout=5
        )
        self.assertEqual(project.project_path, "group/demo")
        self.assertEqual(project.ref, "main")
        self.assertEqual(project.commit, "aaaaaaa")
        self.assertEqual(project.user["username"], "tester")
        self.assertIn("src/aeb.c", project.list_files())
        self.assertIn("aeb_trigger", project.read_file("src/aeb.c"))
        hits = project.search("aeb_trigger", kind="AEB")
        self.assertTrue(hits)
        self.assertTrue(hits[0].path.endswith("src/aeb.c"))
        result = project.evidence("AEB", FakeMF4(), 0.0, 2.0)
        self.assertEqual(result["mode"], "gitlab")
        self.assertEqual(result["commit"], "aaaaaaa")
        self.assertIn("AEB_Trigger", [item["signal"] for item in result["signals"]])
        self.assertTrue(result["conditions"])
        self.assertNotIn(TOKEN, json.dumps(result, default=str))

    def test_versions_include_branch_and_commit(self):
        project = connect_gitlab(
            self.base, TOKEN, "group/demo", "main", username="tester", timeout=5
        )
        refs = [version.ref for version in project.versions()]
        self.assertIn("main", refs)
        self.assertIn(COMMIT["id"], refs)

    def test_commit_hash_selection(self):
        project = connect_gitlab(
            self.base, TOKEN, "group/demo", COMMIT["id"], timeout=5
        )
        self.assertEqual(project.ref, COMMIT["id"])
        self.assertEqual(project.commit, "aaaaaaa")
        self.assertIn("Add AEB", project.commit_subject)

    def test_mcp_code_open_accepts_gitlab(self):
        from packparser.mcp_server import PackServer

        server = PackServer()
        text = server.call_tool(
            "code_open",
            {
                "url": self.base,
                "token": TOKEN,
                "project": "group/demo",
                "ref": "main",
            },
        )["content"][0]["text"]
        payload = json.loads(text)
        self.assertEqual(payload["mode"], "gitlab")
        self.assertNotIn(TOKEN, text)

    def test_non_secret_preferences_only(self):
        settings = FakeSettings()
        save_gitlab_prefs(
            settings,
            "https://gitlab.example.invalid",
            "tester",
            "group/demo",
            "main",
            True,
        )
        saved = settings.values
        self.assertEqual(saved["gitlab_url"], "https://gitlab.example.invalid")
        self.assertEqual(saved["gitlab_user"], "tester")
        self.assertNotIn(TOKEN, json.dumps(saved))
        self.assertFalse(any("token" in key.lower() or "password" in key.lower()
                             for key in saved))
        loaded = load_gitlab_prefs(settings)
        self.assertEqual(loaded["project"], "group/demo")
        self.assertTrue(loaded["remember"])

        # Credentials pasted into a URL or project URL are never persisted.
        save_gitlab_prefs(
            settings,
            "https://user:secret@gitlab.example.invalid/sub",
            "tester",
            "https://user:secret@gitlab.example.invalid/group/demo.git",
            "main",
            True,
        )
        self.assertNotIn("secret", json.dumps(settings.values))
        self.assertEqual(settings.values["gitlab_url"], "")
        self.assertEqual(settings.values["gitlab_project"], "")

        # An old settings file with credentials is cleaned when it is read.
        settings.values["gitlab_remember"] = True
        settings.values["gitlab_url"] = "https://user:old-secret@gitlab.example.invalid"
        settings.values["gitlab_project"] = "https://user:old-secret@gitlab.example.invalid/g/p.git"
        loaded = load_gitlab_prefs(settings)
        self.assertEqual(loaded["url"], "")
        self.assertEqual(loaded["project"], "")
        self.assertNotIn("old-secret", json.dumps(settings.values))

        # Turning remembering off removes even the non-secret fields.
        save_gitlab_prefs(settings, "", "", "", "", False)
        self.assertFalse(settings.value(GITLAB_SETTING_REMEMBER, False, type=bool))
        self.assertNotIn("gitlab_url", settings.values)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class GitLabPanelTests(unittest.TestCase):
    """The Code tab must wire GitLab fields to the background worker."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.settings_dir = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(
            QSettings.Format.IniFormat,
            QSettings.Scope.UserScope,
            cls.settings_dir.name,
        )
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitLab)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.settings_dir.cleanup()

    def setUp(self):
        self.panel = CodePanel()
        self.panel.resize(1200, 360)
        self.panel.show()
        self.panel.gitlab_url.setText(self.base)
        self.panel.gitlab_user.setText("tester")
        self.panel.gitlab_token.setText(TOKEN)
        self.panel.gitlab_project.setEditText("group/demo")
        self.panel.gitlab_version.setEditText("main")
        self.panel.remember_gitlab.setChecked(False)
        self.app.processEvents()

    def tearDown(self):
        self.panel.stop()
        self.panel.close()
        self.app.processEvents()

    def _wait(self, timeout=8.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if self.panel._worker is None:
                return
            time.sleep(0.01)
        self.fail("background GitLab worker did not finish")

    def test_connect_and_inspect_from_code_tab(self):
        self.panel._connect_gitlab()
        self._wait()
        self.assertIsNotNone(self.panel.project)
        self.assertEqual(self.panel.project.mode, "gitlab")
        self.assertIn("Connected GitLab", self.panel.status.text())
        self.assertIn("main", self.panel.project.ref_label)
        self.assertGreaterEqual(self.panel.gitlab_version.count(), 1)

        self.panel.set_mf4(FakeMF4())
        self.panel._inspect("AEB")
        self._wait()
        page = self.panel.result.toHtml()
        self.assertIn("AEB code check", page)
        self.assertIn("aeb_trigger", page)
        self.assertIn("Matched MF4 signals", page)

    def test_enter_in_token_field_connects(self):
        self.panel.gitlab_token.returnPressed.emit()
        self._wait()
        self.assertIsNotNone(self.panel.project)
        self.assertEqual(self.panel.project.mode, "gitlab")

    def test_gitlab_portal_opens_login_and_token_pages(self):
        with patch(
            "packparser.ui.code_panel.QDesktopServices.openUrl",
            return_value=True,
        ) as opened:
            self.panel.gitlab_url.setText("https://gitlab.sw-motion.cn")
            self.panel._open_gitlab_login()
            self.panel._open_gitlab_token()
        urls = [call.args[0].toString() for call in opened.call_args_list]
        self.assertEqual("https://gitlab.sw-motion.cn", urls[0])
        self.assertEqual(
            "https://gitlab.sw-motion.cn/-/user_settings/personal_access_tokens",
            urls[1],
        )
        self.assertIn("browser", self.panel.status.text().lower())

    def test_default_gitlab_address_is_swm(self):
        from packparser.gitlab_link import DEFAULT_GITLAB_URL

        panel = CodePanel()
        try:
            self.assertEqual(DEFAULT_GITLAB_URL, panel.gitlab_url.text())
        finally:
            panel.close()

    def test_load_projects_lists_repositories(self):
        self.panel._load_projects()
        self._wait()
        self.assertGreaterEqual(self.panel.gitlab_project.count(), 1)
        self.assertGreaterEqual(self.panel.gitlab_project.findData("group/demo"), 0)

    def test_token_is_never_written_to_settings(self):
        self.panel._connect_gitlab()
        self._wait()
        settings = QSettings("pack-parser", "pack-parser")
        stored = " ".join(str(settings.value(key)) for key in settings.allKeys())
        self.assertNotIn(TOKEN, stored)
        self.assertNotIn("glpat-", stored)


if __name__ == "__main__":
    unittest.main()

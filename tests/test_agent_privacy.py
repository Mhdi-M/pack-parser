"""Personal-key and privacy tests.

Every user connects their own API key. Nothing that looks like a real secret may
be committed, and the signup/portal helpers must point at the right place.
"""

import re
import unittest
from pathlib import Path
from unittest import mock

import packparser.ui.agent as agent


ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
}
TEXT_SUFFIXES = {
    "",
    ".bat",
    ".cfg",
    ".ini",
    ".json",
    ".md",
    ".ps1",
    ".py",
    ".spec",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
}
# A real key has a long unbroken body; placeholders such as sk-... do not.
SECRET = re.compile(r"(?:sk-|Bearer )[A-Za-z0-9_\-]{16,}")


def repo_text_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        yield path


class RepoPrivacyTests(unittest.TestCase):
    def test_no_secret_looking_tokens_in_tracked_files(self):
        hits = []
        for path in repo_text_files():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for match in SECRET.finditer(text):
                hits.append(f"{path.relative_to(ROOT)}: {match.group(0)[:12]}...")
        self.assertEqual([], hits, "remove real API keys from the repository")

    def test_endpoint_constants_hold_no_key(self):
        for value in (
            agent.COMPANY_BASE,
            agent.COMPANY_MODEL,
            agent.COMPANY_PORTAL,
            agent.PUBLIC_BASE,
            agent.PUBLIC_MODEL,
            agent.PUBLIC_SIGNUP,
            agent.PUBLIC_KEYS,
        ):
            self.assertNotIn("sk-", value)
            self.assertNotIn("Bearer", value)

    def test_company_uses_the_litellm_portal(self):
        self.assertIn("litellm.sw-motion.cn", agent.COMPANY_PORTAL)
        self.assertTrue(agent.COMPANY_PORTAL.endswith("/"))

    def test_free_deepseek_signup_pages(self):
        self.assertTrue(agent.PUBLIC_SIGNUP.startswith("https://platform.deepseek.com/"))
        self.assertTrue(agent.PUBLIC_KEYS.startswith("https://platform.deepseek.com/"))


class SignupUrlTests(unittest.TestCase):
    def test_company_addresses_go_to_the_portal(self):
        for base in (
            agent.COMPANY_BASE,
            "https://litellm.sw-motion.cn/",
            "http://220.248.29.42:23040/v1",
        ):
            self.assertEqual(agent.COMPANY_PORTAL, agent.signup_url(base))

    def test_deepseek_addresses_go_to_the_free_signup(self):
        for base in (agent.PUBLIC_BASE, "https://api.deepseek.com/v1"):
            self.assertEqual(agent.PUBLIC_SIGNUP, agent.signup_url(base))

    def test_unknown_provider_has_no_shortcut(self):
        self.assertEqual("", agent.signup_url("https://example.invalid/v1"))


class NormalizeEndpointTests(unittest.TestCase):
    def test_strips_quotes_and_bearer(self):
        key, base = agent.normalize_endpoint(' "Bearer sk-test" ', agent.PUBLIC_BASE)
        self.assertEqual("sk-test", key)
        self.assertEqual(agent.PUBLIC_BASE, base)

    def test_url_pasted_into_the_key_box_becomes_the_base(self):
        key, base = agent.normalize_endpoint(
            "https://litellm.sw-motion.cn/", agent.DEFAULT_BASE
        )
        self.assertEqual("", key)
        self.assertEqual("https://litellm.sw-motion.cn", base)

    def test_trims_trailing_slash_and_chat_suffix(self):
        _, base = agent.normalize_endpoint(
            "k", "https://api.deepseek.com/v1/chat/completions/"
        )
        self.assertEqual("https://api.deepseek.com/v1", base)

    def test_empty_base_falls_back_to_the_company_gateway(self):
        _, base = agent.normalize_endpoint("k", "")
        self.assertEqual(agent.DEFAULT_BASE, base)


class ProbeTests(unittest.TestCase):
    def test_web_page_is_not_a_connection(self):
        with mock.patch.object(
            agent, "_request", side_effect=agent.NonJsonResponse("answered with a web page")
        ):
            error = agent.probe_connection("k", agent.PUBLIC_BASE)
        self.assertIn("web page", error)

    def test_json_models_list_connects(self):
        with mock.patch.object(agent, "_request", return_value={"data": []}):
            self.assertEqual("", agent.probe_connection("k", agent.PUBLIC_BASE))


if __name__ == "__main__":
    unittest.main()

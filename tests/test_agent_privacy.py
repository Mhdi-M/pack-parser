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
            agent.PUBLIC_BASE,
            agent.PUBLIC_MODEL,
            agent.PUBLIC_SIGNUP,
            agent.PUBLIC_KEYS,
            agent.DEFAULT_BASE,
        ):
            self.assertNotIn("sk-", value)
            self.assertNotIn("Bearer", value)

    def test_no_built_in_api_address(self):
        self.assertEqual("", agent.DEFAULT_BASE)

    def test_private_gateway_is_not_committed(self):
        # Build the needle at runtime so this test file itself never contains
        # the private address that it is checking for.
        needles = ["220.248.29." + "42", "litellm." + "sw-motion.cn"]
        hits = []
        for path in repo_text_files():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for needle in needles:
                if needle in text:
                    hits.append(f"{path.relative_to(ROOT)}: {needle}")
        self.assertEqual([], hits, "remove private API addresses from the repository")

    def test_free_deepseek_signup_pages(self):
        self.assertTrue(agent.PUBLIC_SIGNUP.startswith("https://platform.deepseek.com/"))
        self.assertTrue(agent.PUBLIC_KEYS.startswith("https://platform.deepseek.com/"))


class SignupUrlTests(unittest.TestCase):
    def test_deepseek_addresses_go_to_the_free_signup(self):
        for base in (agent.PUBLIC_BASE, "https://api.deepseek.com/v1"):
            self.assertEqual(agent.PUBLIC_SIGNUP, agent.signup_url(base))

    def test_unknown_provider_has_no_shortcut(self):
        self.assertEqual("", agent.signup_url("https://example.invalid/v1"))
        self.assertEqual("", agent.signup_url(""))


class NormalizeEndpointTests(unittest.TestCase):
    def test_strips_quotes_and_bearer(self):
        key, base = agent.normalize_endpoint(' "Bearer sk-test" ', agent.PUBLIC_BASE)
        self.assertEqual("sk-test", key)
        self.assertEqual(agent.PUBLIC_BASE, base)

    def test_url_pasted_into_the_key_box_becomes_the_base(self):
        key, base = agent.normalize_endpoint(
            "https://api.example.invalid/v1/", agent.DEFAULT_BASE
        )
        self.assertEqual("", key)
        self.assertEqual("https://api.example.invalid/v1", base)

    def test_trims_trailing_slash_and_chat_suffix(self):
        _, base = agent.normalize_endpoint(
            "k", "https://api.deepseek.com/v1/chat/completions/"
        )
        self.assertEqual("https://api.deepseek.com/v1", base)

    def test_empty_base_stays_empty_for_the_user_to_fill(self):
        _, base = agent.normalize_endpoint("k", "")
        self.assertEqual("", base)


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


class FakeSettings:
    """Minimal QSettings stand-in, including the ``type=bool`` coercion."""

    def __init__(self, values=None):
        self.values = dict(values or {})

    def value(self, key, default=None, type=None):
        value = self.values.get(key, default)
        if type is bool and not isinstance(value, bool):
            return str(value).strip().lower() in ("1", "true", "yes", "on")
        return value

    def setValue(self, key, value):
        self.values[key] = value

    def remove(self, key):
        self.values.pop(key, None)

    def sync(self):
        pass


class CredentialPersistenceTests(unittest.TestCase):
    def test_legacy_key_is_loaded_then_erased_without_opt_in(self):
        settings = FakeSettings(
            {agent.SETTING_KEY: "sk-legacy", agent.SETTING_BASE: "https://example/v1"}
        )
        key, base, remember = agent.load_credentials(settings)
        self.assertEqual("sk-legacy", key)
        self.assertEqual("https://example/v1", base)
        self.assertFalse(remember)
        self.assertNotIn(agent.SETTING_KEY, settings.values)
        self.assertNotIn(agent.SETTING_BASE, settings.values)

    def test_remembered_key_survives_a_reload(self):
        settings = FakeSettings(
            {
                agent.SETTING_REMEMBER: True,
                agent.SETTING_KEY: "sk-kept",
                agent.SETTING_BASE: "https://example/v1",
            }
        )
        key, base, remember = agent.load_credentials(settings)
        self.assertEqual("sk-kept", key)
        self.assertTrue(remember)
        self.assertIn(agent.SETTING_KEY, settings.values)

    def test_saving_without_opt_in_keeps_no_secret(self):
        settings = FakeSettings()
        agent.save_credentials(
            settings, "sk-secret", "https://example/v1", "m", "Name", False
        )
        self.assertNotIn(agent.SETTING_KEY, settings.values)
        self.assertNotIn(agent.SETTING_BASE, settings.values)
        self.assertEqual("m", settings.values[agent.SETTING_MODEL])
        self.assertEqual("Name", settings.values[agent.SETTING_NAME])
        self.assertFalse(settings.values[agent.SETTING_REMEMBER])

    def test_saving_with_opt_in_stores_address_and_key(self):
        settings = FakeSettings()
        agent.save_credentials(
            settings, "sk-secret", "https://example/v1", "m", "Name", True
        )
        self.assertEqual("sk-secret", settings.values[agent.SETTING_KEY])
        self.assertEqual("https://example/v1", settings.values[agent.SETTING_BASE])
        self.assertTrue(settings.values[agent.SETTING_REMEMBER])


if __name__ == "__main__":
    unittest.main()

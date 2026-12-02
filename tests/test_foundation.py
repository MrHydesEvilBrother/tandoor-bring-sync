"""Offline validation of localization and storage/security boundaries."""
import os
import tempfile
import unittest
from pathlib import Path

from bridge.config import Config, BridgeError
from bridge.tandoor import TandoorClient
from selfservice.i18n import CATALOGS, select_language
from selfservice.vault import Vault


class LocalizationTests(unittest.TestCase):
    def test_browser_preferences(self):
        cases = {"de": "de", "en": "en", "fr-FR": "en", "de-AT": "de", "en-US": "en",
                 "fr;q=1,de-DE;q=0.8,en;q=0.5": "de", "de;q=0.1,en;q=0.9": "en",
                 "de;q=0,en;q=1": "en", "de;q=garbage,en": "en", "de;q=2,en": "en", "": "en"}
        for header, language in cases.items():
            with self.subTest(header=header):
                self.assertEqual(select_language(header), language)
        self.assertEqual(select_language("en", "de"), "de")
        self.assertEqual(select_language("de", "invalid"), "de")

    def test_catalogs_have_identical_keys_and_format_fields(self):
        import string
        self.assertEqual(set(CATALOGS["en"]), set(CATALOGS["de"]))
        for key in CATALOGS["en"]:
            fields = lambda text: {name for _, name, _, _ in string.Formatter().parse(text) if name}
            self.assertEqual(fields(CATALOGS["en"][key]), fields(CATALOGS["de"][key]))


class BoundaryTests(unittest.TestCase):
    def test_pagination_does_not_forward_tokens_to_other_hosts_or_paths(self):
        client = TandoorClient(None, Config(tandoor_url="https://tandoor.invalid"))
        self.assertEqual(client.safe_url("?page=2"), client.endpoint + "?page=2")
        for url in ("https://evil.invalid/api/shopping-list-entry/", "//evil.invalid/", "/api/user/", "?page=2#fragment"):
            with self.assertRaises(BridgeError):
                client.safe_url(url)

    def test_invalid_list_name_fails_with_controlled_error(self):
        with self.assertRaises(BridgeError):
            Config(tandoor_token="test", bring_email="test@example.invalid", bring_password="test", bring_list_name=None).validate()

    def test_vault_detects_tampering_user_swap_and_missing_key(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            from test_service import profile
            vault.put(profile())
            with vault.db:
                vault.db.execute("UPDATE connections SET uid=2 WHERE uid=1")
            with self.assertRaises(RuntimeError):
                vault.get(2)
            with vault.db:
                vault.db.execute("UPDATE connections SET ciphertext=?", (b"tampered",))
            with self.assertRaises(RuntimeError):
                vault.get(2)
            vault.close()
            Path(directory, "vault.key").unlink()
            with self.assertRaisesRegex(RuntimeError, "missing"):
                Vault(directory)
            self.assertFalse(Path(directory, "vault.key").exists())

    def test_vault_rejects_insecure_key_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            vault.close()
            os.chmod(Path(directory, "vault.key"), 0o644)
            with self.assertRaises(RuntimeError):
                Vault(directory)


class RuntimeConfigTests(unittest.TestCase):
    def test_runtime_rejects_unsafe_origins_and_paths(self):
        import selfservice.__main__ as ui
        from unittest.mock import patch
        for origin in ("http://tandoor.invalid", "https://user:pass@tandoor.invalid", "https://tandoor.invalid/subpath"):
            with patch.object(ui, "BASE", origin), self.assertRaises(RuntimeError):
                ui.validate_runtime()
        with patch.object(ui, "PUBLIC", "//evil.invalid"), self.assertRaises(RuntimeError):
            ui.validate_runtime()
        with patch.object(ui, "BASE", "https://tandoor.invalid"):
            ui.validate_runtime()

"""Startup validates the entire encrypted authority graph."""
import tempfile
import unittest

from selfservice.vault import Vault
from test_connections import state


class AuthorityStartupTests(unittest.TestCase):
    def test_corrupt_new_storage_or_missing_graph_fails_closed(self):
        for corrupt in ('ciphertext','missing','schema'):
            with self.subTest(corrupt=corrupt),tempfile.TemporaryDirectory() as directory:
                v=Vault(directory);v.put(state())
                if corrupt=='ciphertext':v.db.execute('UPDATE ownership_assignments SET ciphertext=?',(b'broken',))
                elif corrupt=='missing':v.db.execute('DELETE FROM ownership_assignments')
                else:v.db.execute('ALTER TABLE sync_intents ADD COLUMN extra TEXT')
                v.close()
                with self.assertRaises(RuntimeError):Vault(directory)

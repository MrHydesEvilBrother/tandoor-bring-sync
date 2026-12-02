"""Version copies and automatic publication policy must remain consistent."""
import json
from pathlib import Path
import unittest
from selfservice import __version__
from selfservice.version import VERSION
ROOT = Path(__file__).resolve().parents[1]
class VersionTests(unittest.TestCase):
    def test_metadata(self):
        self.assertEqual(__version__, VERSION)
        manifest = json.loads((ROOT/'.release-please-manifest.json').read_text())['.']
        config = json.loads((ROOT/'release-please-config.json').read_text())
        # The seed manifest is replaced by the first reviewed release PR.
        self.assertEqual('0.2.0-beta.1' if manifest == '0.0.0' else manifest, VERSION)
        self.assertNotIn('bootstrap-sha', config)
        self.assertNotIn('release-as', config['packages']['.'])
        self.assertIn('org.opencontainers.image.version="'+VERSION+'"', (ROOT/'Dockerfile').read_text())
    def test_standard_release_publication_has_no_manual_gate_or_deployment(self):
        workflow=(ROOT/'.github/workflows/release.yaml').read_text()
        self.assertNotIn('RELEASE_PUBLISH_ENABLED', workflow)
        self.assertNotIn('skip-github-release', workflow)
        self.assertIn('googleapis/release-please-action@', workflow)
        self.assertNotIn('docker push', workflow)

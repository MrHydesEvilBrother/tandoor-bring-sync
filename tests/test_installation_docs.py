import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class InstallationDocsTests(unittest.TestCase):
    def test_quick_starts_use_the_compose_defaults_and_link_to_proxy_and_version_guides(self):
        default_image = (ROOT / '.env.example').read_text().splitlines()
        image_tag = next(line for line in default_image if line.startswith('IMAGE_TAG='))
        for suffix, heading in (('', 'Quick Start'), ('.de', 'Schnellstart')):
            with self.subTest(language=suffix or 'en'):
                readme = ROOT / f'README{suffix}.md'
                start = readme.read_text().split(f'\n## {heading}\n', 1)[1].split('\n## ', 1)[0]
                for setup_value in (image_tag, 'TANDOOR_URL', 'TANDOOR_INSTANCE_ID',
                                    'TRAEFIK_NETWORK', 'TANDOOR_HOST', '127.0.0.1:8080',
                                    '/bring-sync/', 'cat /proc/sys/kernel/random/uuid'):
                    self.assertIn(setup_value, start)
                links = re.findall(r'\]\(([^:)]+)\)', start)
                for path in ('.env.example', 'docker-compose.yml', 'compose-traefik.yaml'):
                    self.assertIn(path, links)
                for name, count in (('INSTALL', 1), ('MAINTENANCE', 1), ('REVERSE_PROXY', 4)):
                    target = f'docs/{name}{suffix}.md'
                    self.assertGreaterEqual(sum(link.startswith(target + '#') for link in links), count)
                for link in links:
                    path, _, anchor = link.partition('#')
                    target = ROOT / path
                    self.assertTrue(target.is_file(), link)
                    if anchor:
                        headings = re.findall(r'^#+ (.+)$', target.read_text(), re.MULTILINE)
                        self.assertIn(anchor, [heading.lower().replace(' ', '-') for heading in headings], link)

    def test_household_guides_explain_shared_list_restrictions(self):
        for suffix, heading in (('', 'Multiple households in one Tandoor space'),
                                ('.de', 'Mehrere Haushalte in einem Tandoor-Bereich')):
            with self.subTest(language=suffix or 'en'):
                guide = (ROOT / f'docs/USER_GUIDE{suffix}.md').read_text()
                section = guide.split(f'\n### {heading}\n', 1)[1].split('\n## ', 1)[0]
                self.assertIn('](https://github.com/TandoorRecipes/recipes/issues/4986)', section)
                if suffix:
                    restrictions = ('nur zu einer aktiven Verbindung', 'alle sichtbaren Artikel',
                                    'nur eigene Artikel', 'unterschiedliche Bring!-Ziele')
                else:
                    restrictions = ('only one active connection', 'all visible items',
                                    'only their own items', 'separate Bring! destinations')
                for restriction in restrictions:
                    self.assertIn(restriction, section)

"""Check catalog parity and exercise both real CLI renderers without any cloud access."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT / 'locales/messages.json').read_text())


class LanguageTest(unittest.TestCase):
    def test_catalog_and_guides_have_matching_contracts(self):
        for key, pair in CATALOG.items():
            with self.subTest(key=key):
                self.assertEqual(set(pair), {'en', 'nl'})
                self.assertTrue(all(pair.values()))
                self.assertNotEqual(pair['en'], pair['nl'])
                self.assertEqual(set(re.findall(r'{\w+}', pair['en'])), set(re.findall(r'{\w+}', pair['nl'])))
        guides = [(ROOT / filename).read_text() for filename in ('README.md', 'README.nl.md')]
        for pattern in (r'--[a-z][a-z-]+', r'(?<=`)onboarding/[\w./-]+'):
            self.assertEqual(set(re.findall(pattern, guides[0])), set(re.findall(pattern, guides[1])))
        self.assertIn('](README.nl.md)', guides[0])
        self.assertIn('](README.md)', guides[1])

    def test_actual_help_validation_status_and_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            (wd / 'installation.json').write_text(json.dumps({'name': 'mn-test', 'provider': 'local-vm'}))
            (wd / 'terraform.tfvars.json').write_text(json.dumps({'region': 'local', 'size': 'existing', 'admin_cidr': '127.0.0.1/32'}))
            (wd / 'phase').write_text('uncertain')
            for language in ('en', 'nl'):
                with self.subTest(language=language):
                    env = os.environ.copy()
                    env.pop('MANAGE_NEXT_LANG', None)
                    if language != 'en':
                        env['MANAGE_NEXT_LANG'] = language
                    def cli(*args):
                        return subprocess.run([sys.executable, ROOT / 'onboard.py', '--state', wd, *args], env=env,
                                              text=True, input='NO\n', capture_output=True)
                    self.assertEqual(cli('--help').stdout, CATALOG['usage'][language])
                    invalid = cli('unknown')
                    self.assertEqual(invalid.returncode, 2)
                    self.assertIn(CATALOG['invalid_arguments'][language], invalid.stderr)
                    self.assertIn(CATALOG['inventory_local-vm'][language], cli('status').stdout)
                    rejected = cli('reconcile')
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertIn(CATALOG['approval'][language].format(text=CATALOG['approve_inventory'][language].format(name='mn-test')), rejected.stdout)
                    self.assertIn(CATALOG['declined'][language], rejected.stderr)
                    self.assertEqual((wd / 'phase').read_text(), 'uncertain')


if __name__ == '__main__':
    unittest.main()

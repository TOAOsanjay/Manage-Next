import json
import os
from pathlib import Path
import re
from string import Formatter
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "manage-next"


def catalog(language):
    return json.loads((ROOT / "locales" / f"{language}.json").read_text(encoding="utf-8"))


class LanguageTests(unittest.TestCase):
    def test_catalog_parity(self):
        english, dutch = catalog("en"), catalog("nl")
        self.assertEqual(english.keys(), dutch.keys())
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                placeholders = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
                self.assertEqual(placeholders(english[key]), placeholders(dutch[key]))

    def test_document_pairs(self):
        for primary, secondary in [("README.md", "README.nl.md"), ("SKILLS.md", "SKILLS.nl.md"),
                                   (".github/pull_request_template.md", "PULL_REQUEST_TEMPLATE.nl.md")]:
            for source, target in [(primary, secondary), (secondary, primary)]:
                path = ROOT / source
                text = path.read_text(encoding="utf-8")
                self.assertIn(os.path.relpath(ROOT / target, path.parent), text)
                for link in re.findall(r"\]\(([^)]+)\)", text):
                    if "://" not in link:
                        self.assertTrue((path.parent / link.split("#", 1)[0]).exists(), link)

    def test_launcher(self):
        for language in ["en", "nl"]:
            with self.subTest(language=language), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                strings = catalog(language)
                env = dict(os.environ, PATH=directory, XDG_STATE_HOME=directory)
                env.pop("MANAGE_NEXT_LANG", None)
                if language == "nl":
                    env["MANAGE_NEXT_LANG"] = language

                def invoke(*args, expected=0, **overrides):
                    result = subprocess.run([sys.executable, LAUNCHER, *args], env={**env, **overrides},
                                            text=True, capture_output=True)
                    self.assertEqual(result.returncode, expected, result.stderr)
                    return (result.stderr if expected else result.stdout).rstrip()

                usage = strings["usage"].format(program=LAUNCHER.name)
                self.assertEqual(invoke("--help"), f"{usage}\n\n{strings['description']}\n\n{strings['options']}\n"
                                 f"  -h, --help  {strings['help']}\n  --prepare   {strings['prepare']}")
                self.assertEqual(invoke("--unknown", expected=2), usage + "\n" +
                                 strings["invalid_arguments"].format(arguments="--unknown"))
                self.assertEqual(invoke(expected=1), strings["missing_agent"])
                self.assertEqual(invoke("--prepare", expected=1, XDG_STATE_HOME=str(ROOT)), strings["invalid_state_directory"])
                self.assertEqual(invoke("--prepare", expected=1), strings["system_error"].format(code="ENOENT", detail="git"))

                # Stand in for pinned Git checkout and mode helper; never fetch or run an agent.
                git = base / "git"
                git.write_text('''#!/bin/sh
case "$1" in
  fetch) exit "${FETCH_STATUS:-0}";;
  checkout) printf '%s\\n' "$4" > revision;;
  rev-parse) IFS= read -r revision < revision; echo "${REVISION_OVERRIDE:-$revision}";;
esac
''')
                git.chmod(0o700)
                failure = invoke("--prepare", expected=1, FETCH_STATUS="7")
                self.assertTrue(failure.startswith(strings["command_failed"].format(code=7, command="git fetch")))
                self.assertEqual(invoke("--prepare", expected=1, REVISION_OVERRIDE="different"), strings["wrong_revision"])
                home, = base.glob("manage-next/*/runtime")
                self.assertEqual((home / "data/projects.md").read_text(),
                                 f"- Manage-Next [local-only] - {strings['checkout']}\n")
                (home / "bin").mkdir()
                mode = home / "bin/fm-project-mode.sh"
                mode.write_text('#!/bin/sh\necho "$MODE"\n')
                mode.chmod(0o700)
                self.assertEqual(invoke("--prepare", expected=1, MODE="unknown"),
                                 strings["invalid_mode"].format(mode="unknown", home=home))
                for posture in ["local-only off", "direct-PR off", "direct-PR on"]:
                    self.assertEqual(invoke("--prepare", MODE=posture), strings["status"].format(root=ROOT, mode=posture))
                (home / "projects/Manage-Next").unlink()
                self.assertEqual(invoke("--prepare", expected=1), strings["wrong_checkout"])

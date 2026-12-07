# Project skills

English | [Nederlands](SKILLS.nl.md)

`.agents/skills/` contains 25 of the 27 originally installed packages and six additional BMAD core skills. The other two packages are optional local installs. These skills are development tools: checking out the repository does not require a Vercel account or production credentials.

| Packages | Source and terms |
| --- | --- |
| `bmad`, `bmod-core-tools`, brainstorming, advanced-elicitation, customize, facilitate, forge-idea and party-mode | [BMAD Method 7.2.1](https://github.com/bmad-code-org/BMAD-METHOD/tree/5b9138e610fb5f9d16e302b4be3f5f031f440864/skills/core-tools), [MIT and attribution](licenses/bmad-core/) |
| `bmod-cis` and all ten CIS agents and workflows | [Creative Intelligence Suite](https://github.com/bmad-code-org/bmad-module-creative-intelligence-suite/tree/3e89a5df66b4d155aa520072fa3288d3067f8dd7/skills), [MIT](licenses/bmad-cis/LICENSE) |
| `impeccable` | [Impeccable](https://github.com/pbakaus/impeccable/tree/d94baf8aebc4a470f0e81cddcb0795d7bf4b76a8), [Apache-2.0 and third-party notices](licenses/impeccable/). The launcher uses a pinned engine and checksums; the first run may download the platform binary. |
| `chrome-extensions`, `modern-web-guidance` | [GoogleChrome](https://github.com/GoogleChrome/modern-web-guidance/tree/583b65a74d801452949eee62242c1e432b804b1e), [Apache-2.0 for code, CC BY 4.0 for documentation and guides](licenses/google-modern-web/NOTICE.md). Included unmodified. Skill searches use Node.js and `npx`. |
| `deploy-to-vercel`, `vercel-cli-with-tokens`, `vercel-composition-patterns`, `vercel-optimize`, `vercel-react-best-practices`, `vercel-react-native-skills`, `vercel-react-view-transitions`, `web-design-guidelines`, `writing-guidelines` | [Vercel Agent Skills, including the MIT statement](https://github.com/vercel-labs/agent-skills/tree/5a37a6329fbad3666c3207392a6a7c0110e92efb#license), [license](licenses/vercel/). Analysis scripts use Node.js; live measurements and deployments require a separately authorized Vercel CLI. |

## Use BMAD

The official setup created the shared configuration and helpers in `_bmad/`. Install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) to run the scripts. Start a project session from the checkout and ask the CIS brainstorming coach for a brainstorming session, or use the problem-solving workflow for a decision. To check the installation offline, run this from the project root:

```sh
skill=.agents/skills/bmad
uv run "$skill/scripts/startup_check.py" --project-root "$PWD" --skill "$PWD/$skill" --root "$PWD/.agents/skills" --no-network
```

## Local only: Chef’s Kiss and Secret Sauce

The author offers [Chef’s Kiss](https://rajiv.nl/chefskiss/) and [Secret Sauce](https://rajiv.nl/secretsauce/) as downloads. No redistribution license has been verified, so neither package is included here. Install them side by side: Secret Sauce builds on Chef’s Kiss. From the project root, run:

```sh
(
  set -eu
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  curl -fsSL https://rajiv.nl/chefskiss/chefs-kiss-skill.zip -o "$tmp/ck.zip"
  curl -fsSL https://rajiv.nl/secretsauce/secret-sauce-skill.zip -o "$tmp/ss.zip"
  unzip -n "$tmp/ck.zip" 'chefs-kiss/*' -d .agents/skills
  unzip -n "$tmp/ss.zip" 'secretsauce/*' -d .agents/skills
  test -s .agents/skills/chefs-kiss/SKILL.md && test -s .agents/skills/secretsauce/SKILL.md
)
```

`-n` leaves existing files intact. Start a new project session after installation. Keep local downloads, BMAD output and personal responses out of Git.

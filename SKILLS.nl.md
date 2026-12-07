# Projectskills

[English](SKILLS.md) | Nederlands

`.agents/skills/` bevat 25 van de 27 oorspronkelijk geïnstalleerde pakketten en zes aanvullende BMAD-corevaardigheden. De twee overige pakketten zijn uitsluitend lokale opties. De skills zijn ontwikkelgereedschap: een checkout vereist geen Vercel-account of productiecredentials.

| Pakketten | Bron en voorwaarden |
| --- | --- |
| `bmad`, `bmod-core-tools`, brainstorming, advanced-elicitation, customize, facilitate, forge-idea en party-mode | [BMAD Method 7.2.1](https://github.com/bmad-code-org/BMAD-METHOD/tree/5b9138e610fb5f9d16e302b4be3f5f031f440864/skills/core-tools), [MIT en attributie](licenses/bmad-core/) |
| `bmod-cis` en alle tien CIS-agenten en workflows | [Creative Intelligence Suite](https://github.com/bmad-code-org/bmad-module-creative-intelligence-suite/tree/3e89a5df66b4d155aa520072fa3288d3067f8dd7/skills), [MIT](licenses/bmad-cis/LICENSE) |
| `impeccable` | [Impeccable](https://github.com/pbakaus/impeccable/tree/d94baf8aebc4a470f0e81cddcb0795d7bf4b76a8), [Apache-2.0 en derden](licenses/impeccable/). De launcher gebruikt de vastgepinde engine en checksums; de eerste uitvoering kan de platformbinary downloaden. |
| `chrome-extensions`, `modern-web-guidance` | [GoogleChrome](https://github.com/GoogleChrome/modern-web-guidance/tree/583b65a74d801452949eee62242c1e432b804b1e), [Apache-2.0 voor code, CC BY 4.0 voor documentatie en gidsen](licenses/google-modern-web/NOTICE.md). Ongewijzigd overgenomen. De zoekopdracht in de skill gebruikt Node.js en `npx`. |
| `deploy-to-vercel`, `vercel-cli-with-tokens`, `vercel-composition-patterns`, `vercel-optimize`, `vercel-react-best-practices`, `vercel-react-native-skills`, `vercel-react-view-transitions`, `web-design-guidelines`, `writing-guidelines` | [Vercel Agent Skills, inclusief de MIT-verklaring](https://github.com/vercel-labs/agent-skills/tree/5a37a6329fbad3666c3207392a6a7c0110e92efb#license), [licentie](licenses/vercel/). Gebruik Node.js voor de analysescripts; live metingen en deployments vereisen afzonderlijk een geautoriseerde Vercel CLI. |

## BMAD gebruiken

De officiële setup heeft de gedeelde configuratie en helpers in `_bmad/` aangemaakt. Installeer [`uv`](https://docs.astral.sh/uv/getting-started/installation/) voor de scripts. Start een projectsessie vanuit de checkout en vraag de CIS-brainstorming-coach om een brainstorm, of kies de probleemoplossingsworkflow voor een beslissing. Voor een offline installatiecontrole, vanaf de projectroot:

```sh
skill=.agents/skills/bmad
uv run "$skill/scripts/startup_check.py" --project-root "$PWD" --skill "$PWD/$skill" --root "$PWD/.agents/skills" --no-network
```

## Alleen lokaal: Chef’s Kiss en Secret Sauce

De auteur biedt [Chef’s Kiss](https://rajiv.nl/chefskiss/) en [Secret Sauce](https://rajiv.nl/secretsauce/) als download aan. Een herdistributielicentie is niet geverifieerd; hun inhoud staat niet in deze repository. Installeer beide naast elkaar (Secret Sauce bouwt voort op Chef’s Kiss). Voer vanuit de projectroot uit:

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

`-n` laat bestaande bestanden intact. Start daarna een nieuwe projectsessie. De lokale downloadmappen, BMAD-uitvoer en persoonlijke antwoorden horen niet in Git.

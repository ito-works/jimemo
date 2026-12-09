# jimemo skill

jimemo turns a template and a content file into one self-contained HTML
page: a briefing, dashboard, catalog or timeline. This folder is its agent
skill; `SKILL.md` is the workflow an agent follows. The tool itself lives
at the repo root: https://github.com/ito-works/jimemo

## Install

```
git clone https://github.com/ito-works/jimemo.git jimemo
cd jimemo
./install.sh
jimemo doctor
```

Requires Python >= 3.13.6, a final release rather than a pre-release.
`install.sh` puts `jimemo` on `PATH` and registers this skill with the
agent harnesses it finds (Claude Code, Codex, Amplifier).

## Give the skill to an agent

`install.sh` does this for you. By hand, copy or link this `skill` folder
into the agent's skills directory, for example `~/.claude/skills/jimemo`
for Claude Code:

```
ln -s "$(pwd)/skill" ~/.claude/skills/jimemo
```

Publishing a page to a private link is optional; set it up with
`jimemo publish setup`.

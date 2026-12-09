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
`install.sh` writes `jimemo` to `~/.local/bin` and registers this skill
with the agent harnesses it finds (Claude Code, Codex, Amplifier). If
`~/.local/bin` is not on your `PATH`, the installer says so; add it before
`jimemo doctor`:

```
export PATH="$HOME/.local/bin:$PATH"
```

## Give the skill to an agent

`install.sh` does this for you. By hand, copy or link this `skill` folder
into the agent's skills directory, for example `~/.claude/skills/jimemo`
for Claude Code. From the repo root:

```
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skill" ~/.claude/skills/jimemo
```

Publishing a page to a private link is optional; set it up with
`jimemo publish setup`.

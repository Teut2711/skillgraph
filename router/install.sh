#!/usr/bin/env bash
# Install the skillgraph router into the current repo (or $1):
#   curl -fsSL https://raw.githubusercontent.com/Teut2711/skillgraph/master/router/install.sh | bash
set -euo pipefail

base="${SKILLGRAPH_URL:-https://raw.githubusercontent.com/Teut2711/skillgraph/master/router}"
target="${1:-.}"
# The engine runs in its own environment, so the repo needs no Python of its own and its packages are left alone.
# uv is installed for this user if missing (official installer, https://docs.astral.sh/uv/).
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    echo "uv not found: installing it from https://astral.sh/uv"
    case "$(uname -s)" in
        MINGW* | MSYS* | CYGWIN*) powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex" ;;
        *) curl -LsSf https://astral.sh/uv/install.sh | sh ;;
    esac
fi
venv="$target/.claude/skills/skillgraph/.venv"
python=""
for inside in Scripts/python.exe bin/python; do
    [ -x "$venv/$inside" ] && python="$venv/$inside"
done
if [ -z "$python" ]; then
    echo "creating $venv"
    uv venv --quiet --python 3.12 "$venv"
    python="$venv/bin/python"
    [ -x "$python" ] || python="$venv/Scripts/python.exe"
fi
# Settings of an earlier version are converted once; nothing else here needs a package.
settings="$target/.claude/skills/skillgraph/config"
if [ -f "$settings.yaml" ] && [ ! -f "$settings.json" ]; then uv pip install --quiet --python "$python" pyyaml; fi

# Download beside the repo, then let sg.py copy: it knows which of the repo's own skills to leave alone.
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
for file in \
    .claude/skills/skillgraph/SKILL.md \
    .claude/commands/skillgraph/help.md \
    .claude/commands/skillgraph/init.md \
    .claude/commands/skillgraph/scan.md \
    .claude/commands/skillgraph/dashboard.md \
    .claude/commands/skillgraph/dashboard-stop.md \
    .claude/commands/skillgraph/learn.md \
    .claude/commands/skillgraph/usage.md \
    .claude/commands/skillgraph/doctor.md \
    .claude/commands/skillgraph/architect.md \
    .claude/commands/skillgraph/tools.md \
    .claude/commands/skillgraph/approve.md \
    .claude/commands/skillgraph/reject.md \
    .claude/commands/skillgraph/me.md \
    .claude/skills/skillgraph/.gitignore \
    .claude/skills/skillgraph/.gitattributes \
    .claude/skills/skillgraph/run.sh \
    .claude/skills/skillgraph/scripts/shared.py \
    .claude/skills/skillgraph/scripts/kinds.py \
    .claude/skills/skillgraph/scripts/manifest.py \
    .claude/skills/skillgraph/scripts/sg.py \
    .claude/skills/skillgraph/scripts/router.py \
    .claude/skills/skillgraph/scripts/graph.py \
    .claude/skills/skillgraph/scripts/checks.py \
    .claude/skills/skillgraph/scripts/approvals.py \
    .claude/skills/skillgraph/scripts/person.py \
    .claude/skills/skillgraph/scripts/launch.py \
    .claude/skills/skillgraph/scripts/repos.py \
    .claude/skills/skillgraph/scripts/scan.py \
    .claude/skills/skillgraph/scripts/state.py \
    .claude/skills/skillgraph/scripts/stop.py \
    .claude/skills/skillgraph/scripts/coach.py \
    .claude/skills/skillgraph/scripts/usage.py \
    .claude/skills/review-comments/SKILL.md \
    .claude/skills/review-comments/.gitignore \
    .claude/skills/review-comments/scripts/review_comments.py \
    .claude/skills/skill-architect/SKILL.md \
    .claude/skills/skill-architect/scripts/architect_skills.py \
    .claude/skills/skill-doctor/SKILL.md \
    .claude/skills/skill-doctor/.gitignore \
    .claude/skills/tool-smith/SKILL.md \
    .claude/skills/hook-plugin/SKILL.md \
    .opencode/commands/skillgraph/help.md \
    .opencode/commands/skillgraph/init.md \
    .opencode/commands/skillgraph/scan.md \
    .opencode/commands/skillgraph/dashboard.md \
    .opencode/commands/skillgraph/dashboard-stop.md \
    .opencode/commands/skillgraph/learn.md \
    .opencode/commands/skillgraph/usage.md \
    .opencode/commands/skillgraph/doctor.md \
    .opencode/commands/skillgraph/architect.md \
    .opencode/commands/skillgraph/tools.md \
    .opencode/commands/skillgraph/approve.md \
    .opencode/commands/skillgraph/reject.md \
    .opencode/commands/skillgraph/me.md \
    .opencode/commands/skillgraph.md \
    .opencode/plugins/skillgraph/index.ts; do
    mkdir -p "$stage/$(dirname "$file")"
    curl -fsSL "$base/$file" -o "$stage/$file"
done

# Copies the files into the repo and adds the hooks.
"$python" "$stage/.claude/skills/skillgraph/scripts/sg.py" install "$target"

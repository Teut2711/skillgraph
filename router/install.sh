#!/usr/bin/env bash
# Install the skillgraph router into the current repo (or $1):
#   curl -fsSL https://raw.githubusercontent.com/Teut2711/skillgraph/master/router/install.sh | bash
set -euo pipefail

base="${SKILLGRAPH_URL:-https://raw.githubusercontent.com/Teut2711/skillgraph/master/router}"
target="${1:-.}"
python=""
for name in python3 python; do
    # Windows ships a "python3" stub that only opens the Store: run it before trusting it.
    if "$name" -c "import sys; sys.exit(sys.version_info < (3, 12))" >/dev/null 2>&1; then python="$name"; break; fi
done
[ -n "$python" ] || { echo "Python 3.12+ is needed" >&2; exit 1; }

for file in \
    .claude/skills/skillgraph/SKILL.md \
    .claude/skills/skillgraph/.gitignore \
    .claude/skills/skillgraph/scripts/sg.py \
    .claude/skills/skillgraph/scripts/router.py \
    .claude/skills/skill-architect/SKILL.md \
    .claude/skills/skill-architect/scripts/architect_skills.py \
    .claude/skills/skill-doctor/SKILL.md \
    .claude/skills/skill-doctor/.gitignore \
    .claude/skills/tool-smith/SKILL.md \
    .opencode/plugins/skillgraph/index.ts; do
    mkdir -p "$target/$(dirname "$file")"
    curl -fsSL "$base/$file" -o "$target/$file"
done

# The files are in place; this adds the hook.
"$python" "$target/.claude/skills/skillgraph/scripts/sg.py" install "$target"

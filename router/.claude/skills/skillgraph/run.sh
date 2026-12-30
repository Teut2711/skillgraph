#!/bin/sh
# Starts a skillgraph script with the Python this machine has, so that committed hooks work on everybody's clone:
#   sh .claude/skills/skillgraph/run.sh skillgraph/scripts/sg.py hook
# Never fails for want of Python: a teammate who has not installed it is told once per session, not at every prompt.
here=$(dirname "$0")
script="$here/../$1"
shift
for own in "$here/.venv/Scripts/python.exe" "$here/.venv/bin/python"; do
    [ -x "$own" ] && exec "$own" "$script" "$@"
done
# Windows has a python3 that only opens the store, so each is tried, not just looked up.
for python in python3 python; do
    "$python" -c 'import sys; sys.exit(sys.version_info < (3, 12))' </dev/null >/dev/null 2>&1 && exec "$python" "$script" "$@"
done
PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null 2>&1 && exec uv run --quiet --no-project --python 3.12 "$script" "$@"
[ "$1" = hint ] && echo '{"systemMessage": "skillgraph is off on this machine, its rules too: it needs Python 3.12 or uv. Run its install.sh once."}'
exit 0

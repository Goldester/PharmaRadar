#!/bin/sh
set -eu
cd "$(dirname "$0")"
for cmd in python3.12 python3; do
    if "$cmd" -c 'import sys; sys.exit(sys.version_info[:2] != (3,12))' 2>/dev/null; then
        exec "$cmd" -I -X utf8 tools/start.py "$@"
    fi
done
if command -v uv >/dev/null 2>&1; then
    exec uv run --no-project --python 3.12 python -I -X utf8 tools/start.py "$@"
fi
echo 'Для запуска установи Python 3.12 с поддержкой venv.' >&2
exit 1

#!/usr/bin/env sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if command -v python3 >/dev/null 2>&1; then
    exec python3 "$root/setup.py" "$@"
fi
printf '%s\n' 'Python 3 is required to run setup.py.' >&2
exit 127

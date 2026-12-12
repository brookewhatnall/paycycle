#!/bin/sh
# Install from this source tree into a new, explicit virtual environment.
set -eu
if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    printf '%s\n' 'Usage: sh scripts/install.sh NEW_VENV_DIRECTORY' >&2
    exit 2
fi
unset PYTHONPATH PYTHONHOME
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
case "$1" in /*) target=$1 ;; *) target=$PWD/$1 ;; esac
python3 -c 'import sys; sys.exit(0) if sys.version_info >= (3, 11) else sys.exit("Paycycle requires Python 3.11 or newer.")'
if [ -e "$target" ] || [ -L "$target" ]; then
    printf 'Install target already exists: %s\n' "$target" >&2
    exit 2
fi
umask 077
mkdir -- "$target"
python3 -m venv "$target"
"$target/bin/python" -m pip --disable-pip-version-check --no-cache-dir install "$source_dir"
printf 'Installed Paycycle: %s/bin/paycycle\n' "$target"

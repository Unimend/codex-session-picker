#!/bin/sh
set -eu
cd "$(dirname "$0")"
for py in python3.14 python3; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c 'from compression import zstd' 2>/dev/null; then
    exec "$py" -I -B app.py "$@"
  fi
done
echo 'Python 3.14+ is required. See README.md.'
exit 1

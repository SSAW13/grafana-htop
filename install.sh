#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ "${GHT_OFFLINE:-0}" == 1 ]]; then
    sha256sum --check --status packages/python.sha256 || {
        echo "Embedded Python is missing or damaged" >&2
        exit 1
    }
    tar -xzf packages/python.tar.gz
    exec ./python/bin/python3 -I -B install.py "$@"
fi
exec /usr/bin/python3 -I install.py "$@"

#!/usr/bin/env bash
set -euo pipefail
stl_worker_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$stl_worker_root"
stl_worker_python=python3
if [[ -x runtime/python/bin/python3 ]]; then stl_worker_python="$stl_worker_root/runtime/python/bin/python3"; fi
while true; do
    "$stl_worker_python" "$stl_worker_root/tools/worker-update-recover.py"
    set +e
    "$stl_worker_python" -E -s -m app.processing_worker "$@"
    stl_worker_exit=$?
    set -e
    if [[ "$stl_worker_exit" != 75 ]]; then exit "$stl_worker_exit"; fi
done

#!/usr/bin/env bash
set -euo pipefail

# warnetech.sh — shell wrapper for the warnetech-core engine.
# Loads .env (if present), then forwards all arguments to core/engine.py.
# Works in proot Debian by selecting a Python that has warnetech-core deps.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
    set -a
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/.env"
    set +a
fi

pick_python() {
    if [[ -n "${WARNETECH_PYTHON:-}" ]]; then
        printf '%s\n' "${WARNETECH_PYTHON}"
        return
    fi
    for candidate in /opt/llm-env/bin/python /opt/aider-venv/bin/python python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 || [[ -x "$candidate" ]]; then
            if "$candidate" -c "import pydantic, httpx, yaml" >/dev/null 2>&1; then
                printf '%s\n' "$candidate"
                return
            fi
        fi
    done
    printf '%s\n' "python3"
}

PYTHON_BIN="$(pick_python)"
exec "$PYTHON_BIN" "${SCRIPT_DIR}/core/engine.py" "$@"

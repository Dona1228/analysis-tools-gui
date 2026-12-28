#!/usr/bin/env bash
set -euo pipefail

GUI_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${GUI_DIR}/.." && pwd)"

# Choose Python interpreter (GUI_PYTHON > active python3)
PYTHON_BIN="${GUI_PYTHON:-$(command -v python3 || true)}"
if [[ -z "${PYTHON_BIN}" || ! -x "${PYTHON_BIN}" ]]; then
    echo "error: executable python3 not found (set GUI_PYTHON=/path/to/python3)" >&2
    exit 1
fi
PYTHON_BIN_DIR="$(cd -- "$(dirname -- "${PYTHON_BIN}")" && pwd)"
export PATH="${PYTHON_BIN_DIR}:${PATH}"

# Avoid /tmp on shared KEKCC login nodes and restrict cache permissions to owner
CACHE_DIR="${GUI_DIR}/.cache"
mkdir -p "${CACHE_DIR}"
chmod 700 "${CACHE_DIR}"
if [[ -z "${TMPDIR:-}" || ! -w "${TMPDIR}" || "${TMPDIR}" == "/tmp" || "${TMPDIR}" == /tmp/* ]]; then
    export TMPDIR="${CACHE_DIR}/tmp"
    mkdir -p "${TMPDIR}"
    chmod 700 "${TMPDIR}"
fi

PORT_ARGS=()
if [[ -n "${GUI_PORT:-}" ]]; then
    PORT_ARGS=(--port "${GUI_PORT}")
fi

cd "${GUI_DIR}"
exec "${PYTHON_BIN}" -m app.web.server --host 127.0.0.1 --repo-root "${REPO_ROOT}" --gui-dir "${GUI_DIR}" ${PORT_ARGS[@]+"${PORT_ARGS[@]}"} "$@"

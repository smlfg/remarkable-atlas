#!/usr/bin/env bash
set -euo pipefail

SCRIPT_SOURCE="${BASH_SOURCE[0]}"
SCRIPT_DIR="$(
  python3 -c 'import os, sys; print(os.path.dirname(os.path.realpath(sys.argv[1])))' \
    "${SCRIPT_SOURCE}"
)"
PLUGIN_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEFAULT_MCP_DIR="${PLUGIN_DIR}/../mcp"
FALLBACK_MCP_DIR="/Users/samuelfleig/Projects/01_WORK/Remarkable/atlas/mcp"

MCP_DIR="${REMARKABLE_ATLAS_MCP_DIR:-${DEFAULT_MCP_DIR}}"
if [[ ! -d "${MCP_DIR}" ]]; then
  MCP_DIR="${FALLBACK_MCP_DIR}"
fi
MCP_DIR="$(cd "${MCP_DIR}" && pwd)"

PYTHON_BIN="${REMARKABLE_ATLAS_PYTHON:-/Users/samuelfleig/venvs/global/bin/python3}"

cd "${MCP_DIR}"
export PYTHONPATH="${MCP_DIR}${PYTHONPATH:+:${PYTHONPATH}}"

exec "${PYTHON_BIN}" -m remarkable_atlas_mcp.server "$@"
#!/usr/bin/env bash
# eow-ps5-recomp — Generic local build + FTP deploy wrapper (no hardcoded game paths).
# Usage: ./scripts/build_and_deploy_ps5.sh <game_dir> [ps5_ip] [storage] [out_dir]
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GAME_DIR="${1:-}"
PS5_IP="${2:-}"
STORAGE="${3:-/mnt/ext1}"
OUT_DIR="${4:-${GAME_DIR}/Out-PS5}"

if [[ -z "${GAME_DIR}" ]]; then
    echo "Usage: $0 <game_dir> [ps5_ip] [storage=/mnt/ext1] [out_dir]" >&2
    exit 1
fi

cd "${REPO_ROOT}"
python3 scripts/build_port_ps5.py \
    --game-dir "${GAME_DIR}" \
    --mode vulkan \
    --storage "${STORAGE}" \
    --out-dir "${OUT_DIR}"

if [[ -n "${PS5_IP}" ]]; then
    python3 scripts/deploy_ftp.py \
        --host "${PS5_IP}" \
        --storage "${STORAGE}" \
        --title-dir "${OUT_DIR}"
fi

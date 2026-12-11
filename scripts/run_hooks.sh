#!/bin/sh
set -e
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/run_mid.sh"
"$ROOT/scripts/run_neighbor.sh"
# 邻路密封钩：按当前落盘口径复现四套样本并与黄金模型逐拍对拍
"$ROOT/scripts/run_seal.sh"
echo "HOOKS_PASS"

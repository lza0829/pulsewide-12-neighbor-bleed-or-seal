#!/bin/sh
# 题面任务一键总验收：按当前落盘口径复现四套样本，翻到对面验证结论互换，再拨回。
# 通过打印 TASK_ACCEPTANCE_PASS，报告写 data/runs/acceptance.json。
set -e
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
if [ -d "$ROOT/.toolchain/bin" ]; then
  PATH="$ROOT/.toolchain/bin:$PATH"; export PATH
fi
cd "$ROOT"
PYTHONPATH="$ROOT" exec python3 -m harness.acceptance "$@"

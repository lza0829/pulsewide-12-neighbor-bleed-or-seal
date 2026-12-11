#!/bin/sh
# 邻路密封矩阵：甲路故障窗内乙路边沿戳记去留，按落盘口径逐拍复现。
# 冷启动后仍是同一口径：脚本先用落盘 state 重新生成 rtl/active_neighbor.vh，
# 试验台再按头文件里的默认口径跑"冷启动现场"样本。
set -e
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
if [ -d "$ROOT/.toolchain/bin" ]; then
  PATH="$ROOT/.toolchain/bin:$PATH"; export PATH
fi
OUT="$ROOT/data/runs"
mkdir -p "$OUT"
cd "$ROOT"
PYTHONPATH="$ROOT" python3 -m harness.neighbor_seal gen-header >/dev/null
RTL="rtl/period_counter.v rtl/duty_compare.v rtl/deadtime_insert.v rtl/edge_stamp.v rtl/mid_reload.v rtl/dual_channel.v rtl/fault_sticky.v rtl/batch_pack.v rtl/pwm_shaper.v rtl/neighbor_seal.v rtl/pwm_top.v"
iverilog -g2012 -I rtl -o "$OUT/seal.vvp" $RTL tb/tb_pwm_neighbor.v
vvp "$OUT/seal.vvp" | tee "$OUT/seal.log"
grep -q "TB_PASS" "$OUT/seal.log"
# 契约：RTL 逐拍记录与 harness.neighbor_seal 黄金模型/翻面不变量对拍
PYTHONPATH="$ROOT" python3 -m harness.neighbor_seal verify --log "$OUT/seal.log"
echo "SEAL_SCRIPT_PASS"

"""邻路故障窗内乙路边沿戳记去留口径的唯一事实源。

题面给定两种互斥口径（同一份甲路故障样本上结论必须相反）：

- ``neighbor_isolate`` 密封不动（``seal_mode=1``）：甲路点亮故障提示的同一时间窗内，
  乙路边沿戳记维持故障前原值，窗口内新沿不记；甲路故障不得把乙路戳记抹掉。
- ``neighbor_share`` 被串清零（``seal_mode=0``）：同一窗口内乙路戳记对外归零，
  故障发生前乙路的旧戳记不得残留；窗口结束后从零重数。

两路各自无故障干净推进时，旁听数据彼此分开——这条原有规矩不随口径切换改变；
四套样本（故障落乙路高段 / 乙路低段 / 死区同低空隙 / 双路皆净对照）必须全程
守同一口径，双路皆净对照在两种口径下都保持绿灯。

本模块负责：

1. 口径选择持久化（``data/state/neighbor_caliber.json``），冷启动后仍读同一口径；
2. 生成 ``rtl/active_neighbor.vh`` 供试验台按落盘口径接线（``NEIGHBOR_SEAL_DEFAULT``）；
3. 与 ``rtl/pwm_top.v`` 采样约定逐拍一致的黄金模型，给出每套样本的乙路戳记序列；
4. 解析 ``data/runs/seal.log`` 的 NB_BEAT / NB_SUM / NB_COLD，做逐拍、翻面与冷启动对拍；
5. 三页绑定：双路旁听页的乙路戳记去留、高低边沿页的乙路读数、终局并读的
   「乙路是否仍算旁听可核」判定必须同口径；占空对照既不得违规偷抹乙路高拍，
   也不得在应当清零时漏抹。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
STATE_FILE = ROOT / "data" / "state" / "neighbor_caliber.json"
POLICY_CONF = ROOT / "policies" / "neighbor_caliber.conf"
HEADER = ROOT / "rtl" / "active_neighbor.vh"
VERIFY_JSON = RUNS / "seal_verify.json"
SEAL_LOG = RUNS / "seal.log"

CALIBER_ISOLATE = "neighbor_isolate"  # 密封不动
CALIBER_SHARE = "neighbor_share"      # 被串清零
CALIBERS: tuple[str, ...] = (CALIBER_ISOLATE, CALIBER_SHARE)
MODE_OF: dict[str, int] = {CALIBER_ISOLATE: 1, CALIBER_SHARE: 0}  # seal_mode
MODE_TO_CALIBER: dict[int, str] = {1: CALIBER_ISOLATE, 0: CALIBER_SHARE}
CALIBER_LABELS: dict[str, str] = {
    CALIBER_ISOLATE: "密封不动",
    CALIBER_SHARE: "被串清零",
}
CALIBER_RULES: dict[str, str] = {
    CALIBER_ISOLATE: "甲路故障窗内乙路边沿戳记维持故障前原值，新沿不记，甲路故障不得抹掉乙路戳记。",
    CALIBER_SHARE: "甲路故障窗内乙路边沿戳记对外归零，故障前旧戳记不得残留，窗后从零重数。",
}
OPPOSITE = {CALIBER_ISOLATE: CALIBER_SHARE, CALIBER_SHARE: CALIBER_ISOLATE}
DEFAULT_CALIBER = CALIBER_ISOLATE

# 四套样本：故障时刻分别落在乙路高电平段 / 乙路低电平段 / 死区同低空隙，
# 外加甲乙两路皆无故障的对照。fault_at 为故障脉冲所在拍位（None = 全程干净），
# hold 为故障提示窗持续的拍数；周期 12 / 占空 4 / 死区 1 下逐拍相位固定。
WINDOW = 48
PERIOD = 12
DUTY = 4
DEAD = 1
HOLD = 10

SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "fault_b_high",
        "cid": 0,
        "name": "邻障落乙路高端",
        "role": "甲路故障时刻落在乙路高电平段：乙路戳记去留结论必须与另一口径相反",
        "fault_at": 6,
        "hold": HOLD,
    },
    {
        "id": "fault_b_low",
        "cid": 1,
        "name": "邻障落乙路低端",
        "role": "甲路故障时刻落在乙路低电平段：乙路戳记去留结论必须与另一口径相反",
        "fault_at": 14,
        "hold": HOLD,
    },
    {
        "id": "fault_dead_gap",
        "cid": 2,
        "name": "邻障落死区空隙",
        "role": "甲路故障时刻落在死区同低空隙：同一联动口径必须照样成立",
        "fault_at": 17,
        "hold": HOLD,
    },
    {
        "id": "clean_control",
        "cid": 3,
        "name": "双路皆净对照",
        "role": "甲乙两路全程无故障：两口径都必须保持绿灯，旁听戳记照常累计",
        "fault_at": None,
        "hold": 0,
    },
]
SCENARIO_BY_ID = {s["id"]: s for s in SCENARIOS}
FAULT_IDS = ("fault_b_high", "fault_b_low", "fault_dead_gap")
FLIP_PAIR_IDS = ("fault_b_high", "fault_b_low")
CLEAN_ID = "clean_control"


# --------------------------------------------------------------------------- #
# 口径选择与持久化
# --------------------------------------------------------------------------- #
def env_caliber() -> str | None:
    for key in ("PULSE_NEIGHBOR_CALIBER", "NEIGHBOR_CALIBER"):
        value = os.environ.get(key)
        if value in CALIBERS:
            return value
    return None


def _persist(caliber: str) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "caliber": caliber,
        "label": CALIBER_LABELS[caliber],
        "rule": CALIBER_RULES[caliber],
        "cold_start": "冷启动后重读本文件，仍按同一套邻路联动口径复现",
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)
    POLICY_CONF.write_text(
        "# 邻路故障窗内乙路戳记去留口径（冷启动后仍按此口径复现）\n"
        "# neighbor_isolate = 密封不动：窗口内乙路戳记维持故障前原值\n"
        "# neighbor_share   = 被串清零：窗口内乙路戳记对外归零\n"
        f"caliber={caliber}\n",
        encoding="utf-8",
    )


def get_caliber() -> tuple[str, str]:
    """返回 (口径 id, 来源 env|file|default)，每次重读以便拨杆即时生效。

    头文件缺失（全新检出）时就地生成一次，使「冷启动后仍同一口径」第一次读取
    即成立；头文件存在却与落盘口径不符时不修复——那正对应「邻障密封钩尚未接入
    改写」，必须如实报为不可核验，交终局并读拦下绿灯。
    """
    env = env_caliber()
    if env is not None:
        caliber, source = env, "env"
    else:
        caliber, source = "", ""
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            cal = data.get("caliber")
            if cal in CALIBERS:
                caliber, source = cal, "file"
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass
        if not caliber:
            try:
                _persist(DEFAULT_CALIBER)
            except OSError:
                return DEFAULT_CALIBER, "default"
            caliber, source = DEFAULT_CALIBER, "default"
    if not HEADER.exists():
        try:
            write_header(caliber)
        except OSError:
            pass
    return caliber, source


def set_caliber(caliber: str) -> str:
    if caliber not in CALIBERS:
        raise ValueError(f"未知邻路口径: {caliber!r}，可选 {CALIBERS}")
    _persist(caliber)
    write_header(caliber)
    return caliber


def write_header(caliber: str | None = None) -> str:
    if caliber is None:
        caliber, _src = get_caliber()
    HEADER.write_text(
        "// 本文件由 harness.neighbor_seal 按 data/state/neighbor_caliber.json 生成，勿手改\n"
        "`ifndef ACTIVE_NEIGHBOR_VH\n"
        "`define ACTIVE_NEIGHBOR_VH\n"
        f"`define NEIGHBOR_SEAL_DEFAULT {MODE_OF[caliber]}\n"
        f'`define NEIGHBOR_CALIBER "{caliber}"\n'
        "`endif\n",
        encoding="utf-8",
    )
    return str(HEADER)


def caliber_options() -> list[dict[str, str]]:
    return [
        {"id": c, "label": CALIBER_LABELS[c], "rule": CALIBER_RULES[c]}
        for c in CALIBERS
    ]


def header_caliber() -> str | None:
    try:
        text = HEADER.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r'`define\s+NEIGHBOR_CALIBER\s+"([^"]+)"', text)
    return m.group(1) if m else None


def identity_status() -> dict[str, Any]:
    """可核验的邻路密封身份：落盘口径与生成头文件必须指向同一口径。"""
    caliber, source = get_caliber()
    head = header_caliber()
    header_ok = head == caliber
    return {
        "caliber": caliber,
        "label": CALIBER_LABELS[caliber],
        "source": source,
        "header_caliber": head,
        "header_ok": header_ok,
        "verifiable": bool(header_ok),
        "detail": (
            f"邻路口径 {caliber}（{CALIBER_LABELS[caliber]}，来源 {source}）；"
            f"运行期头文件 {head or '缺失'}"
        ),
    }


# --------------------------------------------------------------------------- #
# 逐拍黄金模型（复刻 pwm_top 的周期计数 / 死区插入 / 主路戳记 / 故障粘灯 /
# 邻路密封钩，全部按沿前状态更新寄存器）
# --------------------------------------------------------------------------- #
def simulate(
    caliber: str,
    vectors: list[tuple[int, int]],
    period: int = PERIOD,
    duty: int = DUTY,
    dead: int = DEAD,
    settle: int = 3,
) -> list[dict[str, int]]:
    """返回计数窗内逐拍（时钟沿后）的寄存器值。

    vectors[b] = (fault_pulse, clear_fault)，长度即窗长。复位释放后先让死区插入
    在上电电平（raw 高）上稳定 ``settle`` 拍（使能为低、计数不动），随后窗内
    第 0 拍对应 ``enable`` 放开后的第一只时钟沿；试验台按同一约定逐拍打印。
    """
    seal_mode = MODE_OF[caliber]

    count = 0
    wrap = 0
    prev_d = 0
    gap = 0
    rg = 0
    fg = 0
    out_high = 0
    out_low = 1
    sticky = 0
    stamp_prev = 0  # 主路戳记（只看 pwm_p）
    arise = 0
    b_prev = 0
    b_primed = 0
    b_stamp = 0
    b_frozen = 0
    b_wiped = 0

    def step(fp: int, clr: int, enable: int) -> None:
        nonlocal count, wrap, prev_d, gap, rg, fg, out_high, out_low
        nonlocal sticky, stamp_prev, arise, b_prev, b_primed, b_stamp, b_frozen, b_wiped

        raw = 1 if count < duty else 0
        # deadtime_insert：输出块读的是沿前的 gap 寄存器，寄存器在输出之后才更新。
        if (rg and gap != 0) or (fg and gap != 0):
            nout_high, nout_low = 0, 0
        else:
            nout_high, nout_low = raw, (0 if raw else 1)
        if raw and not prev_d:
            nrg, nfg, ngap = 1, 0, dead
        elif (not raw) and prev_d:
            nrg, nfg, ngap = 0, 1, dead
        elif gap != 0:
            nrg, nfg, ngap = rg, fg, gap - 1
        else:
            nrg, nfg, ngap = 0, 0, 0

        # fault_sticky（清除优先）
        if clr:
            nsticky = 0
        elif fp:
            nsticky = 1
        else:
            nsticky = sticky

        # 主路戳记：edge_stamp 每个时钟沿采样沿前 pwm_p，比较沿前 prev。
        # 这里 stamp_prev 记的正是上一沿采到的电平。
        sample_now = out_high
        if sample_now and not stamp_prev:
            narise = arise + 1
        else:
            narise = arise

        # neighbor_seal：采样沿前 pwm_n 与沿前故障窗
        if enable:
            if sticky:
                if seal_mode:
                    nb_prev, nb_primed = out_low, 1
                    nb_stamp, nb_frozen, nb_wiped = b_stamp, 1, 0
                else:
                    nb_prev, nb_primed = out_low, 1
                    nb_stamp, nb_frozen, nb_wiped = 0, 0, 1
            else:
                nb_frozen, nb_wiped = 0, 0
                if not b_primed:
                    nb_prev, nb_primed, nb_stamp = out_low, 1, b_stamp
                elif out_low and not b_prev:
                    nb_prev, nb_primed, nb_stamp = out_low, b_primed, b_stamp + 1
                else:
                    nb_prev, nb_primed, nb_stamp = out_low, b_primed, b_stamp
        else:
            nb_prev, nb_primed = b_prev, b_primed
            nb_stamp, nb_frozen, nb_wiped = b_stamp, b_frozen, b_wiped

        # period_counter
        if not enable:
            ncount, nwrap = count, 0
        elif count >= period - 1:
            ncount, nwrap = 0, 1
        else:
            ncount, nwrap = count + 1, 0

        # 提交
        prev_d, rg, fg, gap = raw, nrg, nfg, ngap
        out_high, out_low = nout_high, nout_low
        sticky = nsticky
        stamp_prev = sample_now  # edge_stamp 的 prev 记的是本沿采到的旧 pwm_p
        arise = narise
        b_prev, b_primed, b_stamp = nb_prev, nb_primed, nb_stamp
        b_frozen, b_wiped = nb_frozen, nb_wiped
        count, wrap = ncount, nwrap

    for _ in range(settle):
        step(0, 0, 0)
    beats: list[dict[str, int]] = []
    for fp, clr in vectors:
        step(fp, clr, 1)
        beats.append({
            "cnt": count,
            "p": out_high,
            "n": out_low,
            "fw": sticky,
            "bst": b_stamp,
            "frz": b_frozen,
            "wip": b_wiped,
            "arise": arise,
        })
    return beats


def vectors_for(spec: dict[str, Any], wlen: int = WINDOW) -> list[tuple[int, int]]:
    vec = [(0, 0)] * wlen
    fault_at = spec["fault_at"]
    if fault_at is None:
        return vec
    hold = spec["hold"]
    vec[fault_at] = (1, 0)
    if hold > 0 and fault_at + hold < wlen:
        vec[fault_at + hold] = (0, 1)
    return vec


def expected_beats(spec: dict[str, Any], caliber: str) -> list[dict[str, int]]:
    return simulate(caliber, vectors_for(spec))


def _pre_stamp(spec: dict[str, Any], caliber: str) -> int:
    """故障发生前（故障拍沿后、窗生效前）乙路已记的戳记数。"""
    beats = expected_beats(spec, caliber)
    if spec["fault_at"] is None:
        return 0
    return beats[spec["fault_at"]]["bst"]


def _observe_cycle(spec: dict[str, Any]) -> int:
    if spec["fault_at"] is None:
        return WINDOW - 1
    return spec["fault_at"] + max(1, spec["hold"] // 2)


def sample_view(spec: dict[str, Any], caliber: str) -> dict[str, Any]:
    beats = expected_beats(spec, caliber)
    obs = _observe_cycle(spec)
    pre = _pre_stamp(spec, caliber)
    window_stamp = beats[obs]["bst"]
    final_stamp = beats[-1]["bst"]
    clean = spec["fault_at"] is None
    if clean:
        verdict = "无故障窗·正常累计"
        b_verifiable = True
        b_verdict = "无故障窗，乙路照常旁听可核"
    elif caliber == CALIBER_ISOLATE:
        verdict = "原样保留"
        b_verifiable = True
        b_verdict = "乙路戳记原样保留，仍算旁听可核"
    else:
        verdict = "被串清零"
        b_verifiable = False
        b_verdict = "乙路戳记被清零，故障前旧戳记不再保留"
    by_cal: dict[str, dict[str, Any]] = {}
    for cal in CALIBERS:
        b = expected_beats(spec, cal)
        by_cal[cal] = {
            "pre_stamp": _pre_stamp(spec, cal),
            "window_stamp": b[obs]["bst"],
            "final_stamp": b[-1]["bst"],
            "verdict": (
                "无故障窗·正常累计" if clean
                else ("原样保留" if cal == CALIBER_ISOLATE else "被串清零")
            ),
        }
    return {
        "id": spec["id"],
        "cid": spec["cid"],
        "name": spec["name"],
        "role": spec["role"],
        "fault_at": spec["fault_at"],
        "hold": spec["hold"],
        "observe_cycle": obs,
        "clean": clean,
        "config": f"period={PERIOD} duty={DUTY} dead={DEAD}",
        "caliber": caliber,
        "caliber_label": CALIBER_LABELS[caliber],
        "pre_stamp": pre,
        "window_stamp": window_stamp,
        "final_stamp": final_stamp,
        "verdict": verdict,
        "b_verifiable": b_verifiable,
        "b_verdict": b_verdict,
        "b_frozen_in_window": beats[obs]["frz"],
        "b_wiped_in_window": beats[obs]["wip"],
        "a_free_stamp": beats[-1]["arise"],  # 甲路自身戳记，独立于乙路去留
        "by_caliber": by_cal,
    }


def ledger(caliber: str) -> dict[str, dict[str, Any]]:
    return {s["id"]: sample_view(s, caliber) for s in SCENARIOS}


# --------------------------------------------------------------------------- #
# 翻面与占空对照口径不变量
# --------------------------------------------------------------------------- #
def flip_view() -> dict[str, Any]:
    by_auth = {c: ledger(c) for c in CALIBERS}
    pair: dict[str, dict[str, Any]] = {}
    for sid in FLIP_PAIR_IDS:
        a = by_auth[CALIBER_ISOLATE][sid]
        b = by_auth[CALIBER_SHARE][sid]
        pair[sid] = {
            "name": a["name"],
            "isolate_verdict": a["verdict"],
            "share_verdict": b["verdict"],
            "isolate_window_stamp": a["window_stamp"],
            "share_window_stamp": b["window_stamp"],
            "flips": (a["window_stamp"] != b["window_stamp"]),
        }
    consistent_all = all(
        by_auth[CALIBER_ISOLATE][sid]["verdict"] != by_auth[CALIBER_SHARE][sid]["verdict"]
        for sid in FAULT_IDS
    )
    clean = by_auth[CALIBER_ISOLATE][CLEAN_ID]
    clean_green = bool(
        clean["final_stamp"] > 0
        and clean["by_caliber"][CALIBER_ISOLATE]["final_stamp"]
        == clean["by_caliber"][CALIBER_SHARE]["final_stamp"]
    )
    return {
        "by_caliber": by_auth,
        "pair": pair,
        "consistent_all_faults": consistent_all,
        "clean_green": clean_green,
        "rule": "四套样本全程守同一联动口径；拨到对面后，故障落乙路高段与低段的清零/保留结论双双互换；"
                "双路皆净对照在两口径下都保持绿灯。",
    }


def duty_wipe_invariant(caliber: str) -> dict[str, Any]:
    """占空对照既不得违规偷抹乙路高拍，也不得在应当清零时漏抹。"""
    led = ledger(caliber)
    rows = []
    for sid in FAULT_IDS:
        v = led[sid]
        if caliber == CALIBER_ISOLATE:
            ok = v["window_stamp"] == v["pre_stamp"] and v["window_stamp"] > 0
            want = "保留故障前高拍"
        else:
            ok = v["window_stamp"] == 0
            want = "窗口内归零"
        rows.append({"id": sid, "name": v["name"], "want": want,
                     "window_stamp": v["window_stamp"], "ok": bool(ok)})
    clean = led[CLEAN_ID]
    clean_ok = bool(
        clean["final_stamp"] > 0
        and clean["by_caliber"][CALIBER_ISOLATE]["final_stamp"]
        == clean["by_caliber"][CALIBER_SHARE]["final_stamp"]
        and not clean["b_wiped_in_window"]
        and not clean["b_frozen_in_window"]
    )
    return {
        "caliber": caliber,
        "rows": rows,
        "clean_ok": clean_ok,
        "ok": all(r["ok"] for r in rows) and clean_ok,
    }


# --------------------------------------------------------------------------- #
# 页面视图（高低边沿 / 双路旁听 / 占空对照 / 终局并读共用）
# --------------------------------------------------------------------------- #
def page_view(caliber: str | None = None) -> dict[str, Any]:
    source = "request"
    if caliber is None:
        caliber, source = get_caliber()
    samples = [sample_view(s, caliber) for s in SCENARIOS]
    flip = flip_view()
    wipe = duty_wipe_invariant(caliber)
    return {
        "title": "邻路密封台账",
        "caliber": caliber,
        "caliber_label": CALIBER_LABELS[caliber],
        "caliber_source": source,
        "options": caliber_options(),
        "cold_start_rule": "冷启动后仍按同一套邻路联动口径复现（读落盘选择）。",
        "samples": samples,
        "flip": flip,
        "wipe": wipe,
        "ok": bool(flip["consistent_all_faults"] and flip["clean_green"] and wipe["ok"]),
    }


def duty_rows(caliber: str | None = None) -> list[list[str]]:
    """占空对照页按当前口径给出的乙路戳记描述（三页绑定的中间一环）。"""
    if caliber is None:
        caliber, _src = get_caliber()
    rows: list[list[str]] = []
    for s in SCENARIOS:
        v = sample_view(s, caliber)
        if v["clean"]:
            desc = f"乙路戳记正常累计 {v['final_stamp']}（双路皆净对照，两口径一致）"
        else:
            desc = (
                f"乙路戳记{v['verdict']}：故障前 {v['pre_stamp']}，"
                f"窗内 {v['window_stamp']}，末拍 {v['final_stamp']}"
            )
        rows.append([f"乙路戳记·{v['name']}", desc])
    return rows


def edge_rows(caliber: str | None = None) -> list[dict[str, Any]]:
    """高低边沿页的乙路读数（每套样本一行）。"""
    if caliber is None:
        caliber, _src = get_caliber()
    out = []
    for s in SCENARIOS:
        v = sample_view(s, caliber)
        out.append({
            "name": v["name"],
            "pre_stamp": v["pre_stamp"],
            "window_stamp": v["window_stamp"],
            "final_stamp": v["final_stamp"],
            "verdict": v["verdict"],
            "caliber": v["caliber"],
            "caliber_label": v["caliber_label"],
            "clean": v["clean"],
            "ok": (
                v["final_stamp"] > 0 if v["clean"]
                else (v["window_stamp"] == v["pre_stamp"] if caliber == CALIBER_ISOLATE
                      else v["window_stamp"] == 0)
            ),
        })
    return out


def neighbor_rows(caliber: str | None = None) -> list[dict[str, Any]]:
    """双路旁听页的乙路戳记去留（每套样本一行）。"""
    if caliber is None:
        caliber, _src = get_caliber()
    out = []
    for s in SCENARIOS:
        v = sample_view(s, caliber)
        out.append({
            "name": v["name"],
            "fault_at": v["fault_at"],
            "window_stamp": v["window_stamp"],
            "final_stamp": v["final_stamp"],
            "verdict": v["verdict"],
            "b_frozen": v["b_frozen_in_window"],
            "b_wiped": v["b_wiped_in_window"],
            "b_verifiable": v["b_verifiable"],
            "b_verdict": v["b_verdict"],
            "caliber": v["caliber"],
            "caliber_label": v["caliber_label"],
            "clean": v["clean"],
        })
    return out


def final_read_verdict() -> dict[str, Any]:
    """终局并读对「乙路是否仍算旁听可核」的单一判定（三页绑定终点）。

    判定必须与乙路戳记去留联动：
      - 密封不动：故障前旧戳记原样保留 -> 乙路仍算旁听可核；
      - 被串清零：窗口内旧戳记对外归零 -> 乙路旧戳记不作数，判为不可核。
    双路皆净对照不设故障窗，乙路照常可核，两口径一致。
    """
    caliber, _src = get_caliber()
    samples = [sample_view(s, caliber) for s in SCENARIOS]
    fault_rows = [s for s in samples if not s["clean"]]
    clean = next(s for s in samples if s["clean"])
    if caliber == CALIBER_ISOLATE:
        rule_ok = all(s["window_stamp"] == s["pre_stamp"] and s["window_stamp"] > 0
                      for s in fault_rows)
        b_verifiable = rule_ok
        reason = ("甲路故障窗内乙路戳记原样保留，故障前旧戳记都在；"
                  "三份故障样本的乙路仍算旁听可核。")
    else:
        rule_ok = all(s["window_stamp"] == 0 for s in fault_rows)
        b_verifiable = False  # 旧戳记已归零，按本口径不再算旁听可核
        reason = ("甲路故障窗内乙路戳记对外归零，故障前旧戳记不再残留；"
                  "按本口径乙路旧戳记不作数（旁听可核的判定随之改变）。")
    clean_ok = bool(clean["final_stamp"] > 0)
    return {
        "caliber": caliber,
        "caliber_label": CALIBER_LABELS[caliber],
        "rule_ok": bool(rule_ok),
        "b_verifiable": bool(b_verifiable),
        "b_verdict": ("乙路仍算旁听可核（戳记原样保留）" if b_verifiable
                      else "乙路旧戳记不作数（窗口内已归零）"),
        "clean_control_green": clean_ok,
        "reason": reason,
    }


# --------------------------------------------------------------------------- #
# 日志解析与逐拍对拍
# --------------------------------------------------------------------------- #
BEAT_RE = re.compile(
    r"NB_BEAT cid=(\d+) mode=(\d+) b=(\d+) cnt=(\d+) p=([01]) n=([01]) "
    r"fw=([01]) bst=(\d+) frz=([01]) wip=([01]) arise=(\d+)"
)
SUM_RE = re.compile(
    r"NB_SUM cid=(\d+) mode=(\d+) bst=(\d+) frz=([01]) wip=([01]) arise=(\d+)"
)
COLD_RE = re.compile(
    r"NB_COLD cid=(\d+) default=([01]) bst=(\d+) frz=([01]) wip=([01])"
)
HEADER_RE = re.compile(r"NEIGHBOR_HEADER caliber=(\S+) default=(\d)")


def parse_log(text: str) -> dict[str, Any]:
    beats: dict[tuple[int, int], list[dict[str, int]]] = {}
    sums: dict[tuple[int, int], dict[str, int]] = {}
    header = None
    cold = None
    for line in text.splitlines():
        m = HEADER_RE.search(line)
        if m:
            header = {"caliber": m.group(1), "default": int(m.group(2))}
            continue
        m = BEAT_RE.search(line)
        if m:
            cid, mode, b, cnt, p, n, fw, bst, frz, wip, arise = m.groups()
            beats.setdefault((int(cid), int(mode)), []).append({
                "b": int(b), "cnt": int(cnt), "p": int(p), "n": int(n),
                "fw": int(fw), "bst": int(bst), "frz": int(frz),
                "wip": int(wip), "arise": int(arise),
            })
            continue
        m = SUM_RE.search(line)
        if m:
            cid, mode, bst, frz, wip, arise = m.groups()
            sums[(int(cid), int(mode))] = {
                "bst": int(bst), "frz": int(frz), "wip": int(wip), "arise": int(arise)
            }
            continue
        m = COLD_RE.search(line)
        if m:
            cid, default, bst, frz, wip = m.groups()
            cold = {"cid": int(cid), "default": int(default), "bst": int(bst),
                    "frz": int(frz), "wip": int(wip)}
    return {"beats": beats, "sums": sums, "header": header, "cold": cold}


def _expected_for_mode(spec: dict[str, Any], mode: int) -> list[dict[str, int]]:
    return expected_beats(spec, MODE_TO_CALIBER[mode])


def check_log_contract(text: str) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    parsed = parse_log(text)
    beats = parsed["beats"]
    header = parsed["header"]
    cold = parsed["cold"]
    want_cal, want_src = get_caliber()

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("邻路密封试验台 TB_PASS", "TB_PASS seal matrix" in text,
        "tb_pwm_neighbor.v 自检通过" if "TB_PASS seal matrix" in text
        else "日志缺少 TB_PASS seal matrix")
    add("仿真运行期口径与落盘一致",
        bool(header and header["caliber"] == want_cal
             and header["default"] == MODE_OF[want_cal]),
        (f"头文件 {header}" if header else "日志缺少 NEIGHBOR_HEADER")
        + f"；落盘 {want_cal}（来源 {want_src}）")

    expected_beats_total = len(SCENARIOS) * len(CALIBERS) * WINDOW
    got = sum(len(v) for v in beats.values())
    add(f"逐拍记录完整（四样本×两口径×{WINDOW}拍）", got == expected_beats_total,
        f"逐拍记录 {got} 条（应为 {expected_beats_total} 条）")

    for spec in SCENARIOS:
        for mode, caliber in MODE_TO_CALIBER.items():
            tag = f"{spec['id']}/{caliber}"
            tr = beats.get((spec["cid"], mode))
            if not tr or len(tr) != WINDOW:
                add(f"日志轨迹存在 {tag}", False,
                    f"记录数 {0 if tr is None else len(tr)}")
                continue
            exp = _expected_for_mode(spec, mode)
            fields = ("cnt", "p", "n", "fw", "bst", "frz", "wip", "arise")
            bad = [i for i in range(WINDOW)
                   if any(tr[i][f] != exp[i][f] for f in fields)]
            add(f"逐拍对拍 {tag}", not bad,
                "RTL 与黄金模型逐拍一致" if not bad
                else f"首处不符拍位 {bad[0]}：log={ {f: tr[bad[0]][f] for f in fields} } "
                     f"model={ {f: exp[bad[0]][f] for f in fields} }")
            # 汇总行末拍戳记
            srow = parsed["sums"].get((spec["cid"], mode))
            add(f"末拍汇总对拍 {tag}",
                bool(srow and srow["bst"] == exp[-1]["bst"]
                     and srow["arise"] == exp[-1]["arise"]),
                f"日志 {srow}；模型 bst={exp[-1]['bst']} arise={exp[-1]['arise']}")

    # 关键结论：同一样本上两口径乙路窗内戳记相反。
    for sid in FAULT_IDS:
        cid = SCENARIO_BY_ID[sid]["cid"]
        iso = beats.get((cid, 1))
        shr = beats.get((cid, 0))
        obs = _observe_cycle(SCENARIO_BY_ID[sid])
        ok = bool(iso and shr and iso[obs]["bst"] > 0 and shr[obs]["bst"] == 0)
        add(f"故障样本两口径窗内戳记相反 {sid}", ok,
            f"密封窗内={iso[obs]['bst'] if iso else '-'}；"
            f"串清零窗内={shr[obs]['bst'] if shr else '-'}")

    # 双路皆净对照：两口径逐拍完全一致且无抹除标记。
    clean = SCENARIO_BY_ID[CLEAN_ID]
    c1 = beats.get((clean["cid"], 1))
    c0 = beats.get((clean["cid"], 0))
    clean_ok = bool(
        c1 and c0 and all(
            c1[i]["bst"] == c0[i]["bst"] and c1[i]["frz"] == 0 and c1[i]["wip"] == 0
            and c0[i]["frz"] == 0 and c0[i]["wip"] == 0 and c1[i]["fw"] == 0
            for i in range(WINDOW)
        ) and c1[-1]["bst"] > 0
    )
    add("双路皆净对照两口径一致且保持绿灯", clean_ok,
        f"密封末拍={c1[-1]['bst'] if c1 else '-'}；串清零末拍={c0[-1]['bst'] if c0 else '-'}")

    # 冷启动现场：试验台不显式拨 mode，按头文件落盘默认口径复现故障高段样本。
    if cold is None:
        add("冷启动现场按落盘口径复现", False, "日志缺少 NB_COLD")
    else:
        want_mode = MODE_OF[want_cal]
        want_beats = expected_beats(SCENARIO_BY_ID["fault_b_high"], want_cal)
        add("冷启动现场按落盘口径复现",
            cold["default"] == want_mode and cold["bst"] == want_beats[_observe_cycle(
                SCENARIO_BY_ID["fault_b_high"])]["bst"],
            f"default={cold['default']} bst={cold['bst']}；"
            f"落盘 {want_cal} 应 default={want_mode}、"
            f"观察拍 bst={want_beats[_observe_cycle(SCENARIO_BY_ID['fault_b_high'])]['bst']}")

    return checks


def pure_contract_checks() -> list[dict[str, Any]]:
    flip = flip_view()
    wipe = duty_wipe_invariant(get_caliber()[0])
    checks = [
        {"name": "四套样本齐全（高段/低段/死区/皆净对照）",
         "ok": all(sid in SCENARIO_BY_ID for sid in FAULT_IDS + (CLEAN_ID,)),
         "detail": " + ".join(s["name"] for s in SCENARIOS)},
        {"name": "三份故障样本两口径结论全部相反",
         "ok": flip["consistent_all_faults"],
         "detail": "；".join(
             f"{flip['pair'][sid]['name']}：密封={flip['pair'][sid]['isolate_verdict']}，"
             f"串清零={flip['pair'][sid]['share_verdict']}"
             for sid in FLIP_PAIR_IDS)},
        {"name": "双路皆净对照两口径皆绿灯",
         "ok": flip["clean_green"],
         "detail": "对照样本在两口径下末拍戳记相同且大于零"},
        {"name": "占空对照不违规偷抹且应清零时未漏抹",
         "ok": wipe["ok"],
         "detail": "；".join(f"{r['name']}={r['want']}(窗内{r['window_stamp']})" for r in wipe["rows"])},
    ]
    return checks


def run_verify(log_path: Path | str | None = None, write: bool = True) -> dict[str, Any]:
    log_path = Path(log_path) if log_path else SEAL_LOG
    checks = pure_contract_checks()
    if log_path.exists():
        checks.extend(check_log_contract(
            log_path.read_text(encoding="utf-8", errors="replace")))
    else:
        checks.append({"name": "邻路密封仿真日志存在", "ok": False,
                       "detail": f"缺少 {log_path}"})
    passed = all(c["ok"] for c in checks)
    caliber, source = get_caliber()
    try:
        log_label = str(log_path.relative_to(ROOT))
    except ValueError:
        log_label = str(log_path)
    report = {
        "ok": passed,
        "caliber": caliber,
        "caliber_label": CALIBER_LABELS[caliber],
        "caliber_source": source,
        "log": log_label,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "checks": checks,
    }
    if write:
        RUNS.mkdir(parents=True, exist_ok=True)
        VERIFY_JSON.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def load_verify() -> dict[str, Any] | None:
    if not VERIFY_JSON.exists():
        return None
    try:
        return json.loads(VERIFY_JSON.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def consistency_check() -> dict[str, Any]:
    """双路旁听页 / 高低边沿页 / 占空对照 / 终局并读四处同口径的一致性结论。"""
    caliber, source = get_caliber()
    ident = identity_status()
    pv = page_view(caliber)
    verify = load_verify()
    nrows = {r["name"]: r for r in neighbor_rows(caliber)}
    erows = {r["name"]: r for r in edge_rows(caliber)}
    final = final_read_verdict()
    pages_agree = all(
        nrows[n]["window_stamp"] == erows[n]["window_stamp"] for n in nrows
    )
    # 乙路"仍算旁听可核"必须严格跟着戳记去留走：被抹掉的样本判为不可核，
    # 保留或干净的样本判为可核；终局并读的整体判定等于四套样本的合取。
    final_link = all(
        nrows[n]["b_verifiable"] == (not nrows[n]["b_wiped"]) for n in nrows
    )
    overall_verifiable = all(nrows[n]["b_verifiable"] for n in nrows)
    clauses = [
        {"name": "运行期头文件与落盘口径一致",
         "ok": ident["verifiable"],
         "detail": ident["detail"]},
        {"name": "四套样本全程守同一联动口径",
         "ok": pv["flip"]["consistent_all_faults"],
         "detail": "；".join(
             f"{pv['flip']['pair'][sid]['name']}="
             f"{pv['flip']['pair'][sid]['isolate_window_stamp']}↔"
             f"{pv['flip']['pair'][sid]['share_window_stamp']}"
             for sid in FLIP_PAIR_IDS)},
        {"name": "双路皆净对照两口径皆绿灯",
         "ok": pv["flip"]["clean_green"],
         "detail": "对照样本无故障窗、戳记正常累计"},
        {"name": "占空对照乙路高拍口径不违规",
         "ok": pv["wipe"]["ok"],
         "detail": "；".join(f"{r['name']}={r['want']}" for r in pv["wipe"]["rows"])},
        {"name": "双路旁听页与高低边沿页乙路戳记同值",
         "ok": pages_agree,
         "detail": "；".join(
             f"{n}：旁听 {nrows[n]['window_stamp']} / 边沿 {erows[n]['window_stamp']}"
             for n in nrows)},
        {"name": "终局并读「乙路是否仍算旁听可核」与戳记去留联动",
         "ok": bool(final_link and final["rule_ok"] and final["clean_control_green"]),
         "detail": f"{final['b_verdict']}；{final['reason']}"},
        {"name": "邻路密封日志按当前口径复核",
         "ok": bool(verify and verify.get("ok") and verify.get("caliber") == caliber),
         "detail": (f"日志口径={verify.get('caliber')} 当前={caliber}"
                    if verify else "尚未跑 run_seal.sh")},
    ]
    consistent = all(c["ok"] for c in clauses)
    return {"consistent": consistent, "caliber": caliber,
            "caliber_label": CALIBER_LABELS[caliber], "source": source,
            "final_read": final, "clauses": clauses}


def short_lines(caliber: str | None = None) -> list[str]:
    if caliber is None:
        caliber, _src = get_caliber()
    pv = page_view(caliber)
    lines = [
        f"当前邻路联动口径：{pv['caliber_label']}（{pv['caliber']}）；{pv['cold_start_rule']}",
    ]
    for s in pv["samples"]:
        if s["clean"]:
            lines.append(f"{s['name']}：无故障窗，乙路戳记正常累计 {s['final_stamp']}，两口径一致")
        else:
            lines.append(
                f"{s['name']}：乙路戳记{s['verdict']}（故障前 {s['pre_stamp']} → 窗内 {s['window_stamp']}）"
            )
    pair = pv["flip"]["pair"]
    lines.append(
        "翻面对调："
        + "；".join(
            f"{pair[sid]['name']} {pair[sid]['isolate_window_stamp']}↔{pair[sid]['share_window_stamp']}"
            for sid in FLIP_PAIR_IDS
        )
    )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="邻路故障窗乙路戳记口径契约核验")
    parser.add_argument("command", nargs="?", default="verify",
                        choices=["verify", "gen-header", "show"])
    parser.add_argument("--log", default=None)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "gen-header":
        print(f"neighbor caliber header written: {write_header()}")
        return 0
    if args.command == "show":
        for line in short_lines():
            print(line)
        return 0
    report = run_verify(args.log, write=not args.no_write)
    print(f"邻路口径核验：{'PASS' if report['ok'] else 'FAIL'}"
          f"（当前口径 {report['caliber_label']}={report['caliber']}）")
    for chk in report["checks"]:
        print(f"  [{'PASS' if chk['ok'] else 'FAIL'}] {chk['name']} —— {chk['detail']}")
    if not report["ok"]:
        raise SystemExit(1)
    print("NEIGHBOR_SEAL_CONTRACT_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

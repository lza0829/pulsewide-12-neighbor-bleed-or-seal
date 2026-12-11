from __future__ import annotations

import subprocess
from pathlib import Path

from harness import duty_table, dual_slot, neighbor_seal, synth_parse, wave_parse

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"

_NOISE = (
    "TB_PASS",
    "TB_FAIL",
    "SIM_PASS",
    "SIM_FAIL",
    "SYNTH_PASS",
    "SYNTH_FAIL",
    "CONJ_PASS",
    "HOOKS_PASS",
    "SEAL_SCRIPT_PASS",
    "NEIGHBOR_CONTRACT_PASS",
    "NEIGHBOR_SEAL_CONTRACT_PASS",
    "Yosys",
    "End of script",
    "Time spent",
    "Logfile hash",
    "CPU:",
    "MEM:",
    "$ne",
    "$not",
    "$reduce",
    "$sub",
    "opt_merge",
    "opt_expr",
    "Number of ",
    "Executing ",
    "Printing ",
    "Removed ",
    "Wire ",
    "Module ",
    "Dumping ",
    "Generating ",
)

_RAW_PREFIXES = ("NB_BEAT", "NB_SUM", "NB_COLD", "NB_FAIL", "NEIGH_BEAT", "NEIGHBOR_HEADER", "NB_MATRIX_START")


def _run(script: str) -> tuple[bool, str]:
    path = ROOT / "scripts" / script
    RUNS.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["sh", str(path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=240,
    )
    text = ((proc.stdout or "") + chr(10) + (proc.stderr or "")).strip()
    return proc.returncode == 0, text


def _clean_lines(log: str, fallback: list[str]) -> list[str]:
    """只留可读短句；丢掉仿真/综合工具原文与结构包痕迹。"""
    out: list[str] = []
    for ln in (log or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if s[0] in "{[":
            continue
        if s.startswith(("     $", "$")):
            continue
        if s.startswith(_RAW_PREFIXES):
            continue
        if any(tok in s for tok in _NOISE):
            continue
        if "=" in s and any(k in s for k in ("period", "duty", "expect_")):
            # 设定行留给表格，不进正文行
            continue
        out.append(s)
    return out[-6:] if out else list(fallback)


def _caliber_lines(pv: dict) -> list[str]:
    flip = pv["flip"]
    pair = flip["pair"]
    return [
        f"当前邻路联动口径：{pv['caliber_label']}（{pv['caliber']}，来源 {pv['caliber_source']}）；"
        "冷启动后仍按同一口径复现。",
        "翻面对调："
        + "；".join(
            f"{pair[sid]['name']} 密封 {pair[sid]['isolate_window_stamp']} ↔ "
            f"串清零 {pair[sid]['share_window_stamp']}"
            for sid in neighbor_seal.FLIP_PAIR_IDS
        ),
        "双路皆净对照在两口径下都保持绿灯：" + ("成立" if flip["clean_green"] else "不成立"),
    ]


def catalog_view() -> dict:
    names = (ROOT / "data" / "fixtures" / "scenario_names.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    seal_names = [s["name"] for s in neighbor_seal.SCENARIOS]
    return {
        "title": "脉册开场",
        "summary": f"已装夹具 {len(names)} 套，覆盖占空、死区、中途改册、双路旁听与邻路密封四套样本",
        "lines": [
            "本册主骨是周期占空与死区，不是片选移位，也不是起止位成帧。",
            "夹具只作现象样本；通关要仿真、综合晒单与页面对拍同时站住。",
            "本批补齐邻路密封四套：甲路故障落乙路高段、乙路低段、死区同低空隙，外加双路皆净对照。",
            "四套样本在本页名册、双路旁听页与波形巡检页按同名一一对应复现。",
        ],
        "table": {
            "headers": ["序号", "夹具"],
            "rows": [[str(i), n] for i, n in enumerate(names, 1)],
        },
        "seal_names": seal_names,
        "ok": True,
    }


def period_view() -> dict:
    return {
        "title": "周期刻度",
        "summary": "一圈从零数到期末再回绕",
        "lines": [
            "周期长度决定高低轮换的一圈有多长。",
            "改周期听边由策略空桩决定，题面不点名路径。",
        ],
        "table": {
            "headers": ["刻度", "对外观感"],
            "rows": [["回绕", "期末回到起点"], ["使能", "关掉则停在原地"]],
        },
        "ok": True,
    }


def run_duty() -> dict:
    ok, log = _run("run_duty.sh")
    pv = neighbor_seal.page_view()
    rows = duty_table.duty_rows()
    rows.extend(neighbor_seal.duty_rows(pv["caliber"]))
    return {
        "title": "占空对照",
        "summary": (
            "占空夹具已跑通，乙路戳记按当前口径统一出账" if ok else "占空对照未过"
        ),
        "lines": [*_caliber_lines(pv), *_clean_lines(
            log, ["高电平拍数已与设定对上"] if ok else ["占空高拍数未对上设定"])],
        "table": {"headers": ["设定", "说明"], "rows": rows},
        "caliber": pv["caliber"],
        "caliber_label": pv["caliber_label"],
        "neighbor_seal": pv,
        "ok": ok and pv["ok"],
    }


def edges_view() -> dict:
    pv = neighbor_seal.page_view()
    rows: list[list[str]] = [
        ["升高", "高脚亮起"],
        ["降低", "高脚落下"],
        ["空隙", "高低都安静"],
    ]
    lines = [
        "上升沿会记一记戳；乙路的边沿戳记同样只数抬升。",
        "死区空隙里高低可以同时安静。",
        *_caliber_lines(pv),
    ]
    for r in neighbor_seal.edge_rows(pv["caliber"]):
        if r["clean"]:
            lines.append(f"【{r['name']}】无故障窗，乙路戳记正常累计 {r['final_stamp']}。")
            rows.append([f"乙路戳记·{r['name']}", f"末拍 {r['final_stamp']}（双路皆净）"])
        else:
            lines.append(
                f"【{r['name']}】乙路戳记{r['verdict']}：故障前 {r['pre_stamp']} → "
                f"窗内 {r['window_stamp']} → 末拍 {r['final_stamp']}。"
            )
            rows.append([
                f"乙路戳记·{r['name']}",
                f"故障前 {r['pre_stamp']} / 窗内 {r['window_stamp']} / 末拍 {r['final_stamp']}",
            ])
    return {
        "title": "高低边沿",
        "summary": f"高脚与低脚对外可核，死区可同低；乙路戳记跟随当前口径「{pv['caliber_label']}」",
        "lines": lines,
        "table": {"headers": ["边沿 / 样本", "观感"], "rows": rows},
        "caliber": pv["caliber"],
        "caliber_label": pv["caliber_label"],
        "neighbor_seal": pv,
        "ok": pv["ok"],
    }


def run_dead() -> dict:
    ok, log = _run("run_dead.sh")
    return {
        "title": "死区空隙",
        "summary": "死区夹具已跑通" if ok else "死区空隙未过",
        "lines": _clean_lines(
            log,
            ["高低同低的空隙拍数已核"] if ok else ["死区空隙拍数未核过"],
        ),
        "table": {"headers": ["设定", "说明"], "rows": duty_table.dead_rows()},
        "ok": ok,
    }


def run_mid() -> dict:
    ok, log = _run("run_mid.sh")
    return {
        "title": "中途改册",
        "summary": "中途改册激励已跑通" if ok else "中途改册未过",
        "lines": _clean_lines(
            log,
            ["中途改动已按激励走完一圈"] if ok else ["中途改册激励未过"],
        ),
        "ok": ok,
    }


def neighbor_view() -> dict:
    ok_n, log = _run("run_neighbor.sh")
    probe = dual_slot.probe_parallel()
    log_check = dual_slot.verify_neighbor_log()
    ok_seal, seal_log = _run("run_seal.sh")
    seal_report = neighbor_seal.run_verify()
    pv = neighbor_seal.page_view()
    okay = ok_n and probe["ok"] and log_check["ok"] and ok_seal and seal_report["ok"]
    key_checks = [
        c for c in log_check["checks"]
        if c["name"] in (
            "甲路 a_seen 只跟随 pwm_p（允许一拍延迟）",
            "乙路 b_seen 只跟随 pwm_n（允许一拍延迟）",
            "上升沿戳记与 pwm_p 抬升一致",
        )
    ]
    lines = [
        f"甲路私有读：{' '.join(probe['a'])}",
        f"乙路私有读：{' '.join(probe['b'])}",
        f"双线程并发重读 {probe['rounds']} 轮：{'序列各自独立无串扰' if probe['stress_ok'] else '发生串扰'}",
        *_caliber_lines(pv),
        *[f"{'通过' if c['ok'] else '未过'}：{c['name']}（{c['detail']}）" for c in key_checks],
        f"邻路密封矩阵：{sum(1 for c in seal_report['checks'] if c['ok'])}/"
        f"{len(seal_report['checks'])} 项通过；乙路戳记按「{pv['caliber_label']}」去留。",
        *_clean_lines(log, ["双路激励已分开核对"] if ok_n else ["双路激励未过"]),
    ]
    rows = [
        ["激励脚本", "通过" if ok_n else "失败"],
        ["私有标记并发读", "分开" if probe["ok"] else "串了"],
        ["甲路跟 pwm_p", "通过" if any(c["ok"] and c["name"].startswith("甲路") for c in log_check["checks"]) else "失败"],
        ["乙路跟 pwm_n", "通过" if any(c["ok"] and c["name"].startswith("乙路") for c in log_check["checks"]) else "失败"],
        ["邻路密封矩阵", "通过" if seal_report["ok"] else "未过"],
    ]
    for r in neighbor_seal.neighbor_rows(pv["caliber"]):
        if r["clean"]:
            rows.append([f"乙路戳记·{r['name']}", f"正常累计 {r['final_stamp']}（无故障窗）"])
        else:
            rows.append([
                f"乙路戳记·{r['name']}",
                f"{r['verdict']}（窗内 {r['window_stamp']}，{r['b_verdict']}）",
            ])
    return {
        "title": "双路旁听",
        "summary": (
            f"两路私有标记分开核对无串改；乙路戳记按「{pv['caliber_label']}」去留，"
            "与高低边沿页、终局并读同口径"
            if okay else "双路旁听未过：旁听串扰或邻路密封口径脱节"
        ),
        "lines": lines,
        "table": {"headers": ["项", "结果"], "rows": rows},
        "caliber": pv["caliber"],
        "caliber_label": pv["caliber_label"],
        "neighbor_seal": pv,
        "seal_verify": seal_report,
        "marks": {"a": probe["a"], "b": probe["b"], "rounds": probe["rounds"]},
        "ok": okay,
    }


def batch_view() -> dict:
    ok, log = _run("run_batch.sh")
    return {
        "title": "合装名册",
        "summary": "合装基线已跑" if ok else "合装名册未过",
        "lines": _clean_lines(
            log,
            ["合装名册基线已齐"] if ok else ["合装名册基线未过"],
        ),
        "ok": ok,
    }


def wave_view() -> dict:
    ok_sim, log = _run("run_sim.sh")
    ok_seal, seal_log = _run("run_seal.sh")
    report = neighbor_seal.run_verify()
    rows = wave_parse.scenario_rows()
    seal_names = {s["name"] for s in neighbor_seal.SCENARIOS}
    seal_rows = [r for r in rows if r[1] in seal_names]
    lines = _clean_lines(
        log,
        ["基线高低轮换已能对上夹具"] if ok_sim else ["基线波形巡检未过"],
    )
    lines.append(
        f"邻路密封四套波形复现：{'全部可核' if ok_seal and report['ok'] else '存在未过项'}；"
        f"邻路契约 {sum(1 for c in report['checks'] if c['ok'])}/{len(report['checks'])} 项通过。"
    )
    for r in seal_rows:
        lines.append(f"场景 {r[0]}《{r[1]}》状态：{r[2]}")
    return {
        "title": "波形巡检",
        "summary": (
            "基线波形与邻路密封四套样本均已绿" if ok_sim and ok_seal and report["ok"]
            else "波形巡检未过"
        ),
        "lines": lines,
        "table": {"headers": ["序号", "夹具", "状态"], "rows": rows},
        "ok": ok_sim and ok_seal and report["ok"],
    }


def run_synth() -> dict:
    ok, log = _run("run_synth.sh")
    st = synth_parse.synth_status()
    clean = ok and not st["latch_hit"]
    return {
        "title": "综合晒单",
        "summary": "综合无锁存痕迹，独立核验过关" if clean else "综合晒单未过或仍见锁存痕迹",
        "lines": st["lines"]
        or _clean_lines(
            log,
            ["综合晒单已干净"] if clean else ["综合晒单仍见异常"],
        ),
        "ok": clean,
        "independent_check": "波形巡检与综合晒单是两项独立核验，互不替代",
    }


def seal_view() -> dict:
    """邻路密封口径页：拨杆 + 四套样本乙路戳记去留 + 翻面矩阵 + 终局并读联动。"""
    ok, log = _run("run_seal.sh")
    report = neighbor_seal.run_verify()
    pv = neighbor_seal.page_view()
    cons = neighbor_seal.consistency_check()
    final = cons["final_read"]
    failed = [c for c in report["checks"] if not c["ok"]]
    rows = [[c["name"], "通过" if c["ok"] else "未过", c["detail"][:80]] for c in report["checks"]]
    lines = [
        f"邻路密封矩阵脚本：{'通过' if ok else '失败'}；契约核验 "
        f"{len(report['checks']) - len(failed)}/{len(report['checks'])} 项。",
        *_caliber_lines(pv),
        f"终局并读对「乙路是否仍算旁听可核」的判定："
        f"{'是' if final['b_verifiable'] else '否'}——{final['b_verdict']}",
        *[f"[{'PASS' if c['ok'] else 'FAIL'}] {c['name']}：{c['detail']}"
          for c in report["checks"] if not c["ok"]],
    ]
    for s in pv["samples"]:
        if s["clean"]:
            lines.append(f"【{s['name']}】无故障窗，乙路戳记正常累计 {s['final_stamp']}，两口径一致。")
        else:
            lines.append(
                f"【{s['name']}】乙路戳记{s['verdict']}：故障前 {s['pre_stamp']} → "
                f"窗内 {s['window_stamp']} → 末拍 {s['final_stamp']}。"
            )
    return {
        "title": "邻路密封",
        "summary": (
            f"甲路故障窗内乙路戳记按「{pv['caliber_label']}」去留，四套样本与翻面对调全部成立"
            if ok and report["ok"] else "邻路密封口径核验存在未过项"
        ),
        "lines": lines,
        "table": {"headers": ["核验项", "结果", "明细"], "rows": rows},
        "caliber": pv["caliber"],
        "caliber_label": pv["caliber_label"],
        "neighbor_seal": pv,
        "verify": report,
        "consistency": cons,
        "final_read": final,
        "ok": ok and report["ok"],
        "independent_check": "乙路旁听数据与甲路故障窗联动，但不混同成甲路的表述",
    }


def seal_caliber_view() -> dict:
    """拨杆视图：只读口径与翻面契约（GET 不触发仿真）。"""
    caliber, source = neighbor_seal.get_caliber()
    pv = neighbor_seal.page_view(caliber)
    return {
        "title": "邻路密封拨杆",
        "summary": f"当前口径「{pv['caliber_label']}」，冷启动后仍按此口径复现",
        "lines": _caliber_lines(pv),
        "table": {
            "headers": ["样本", "密封不动（窗内戳记）", "被串清零（窗内戳记）"],
            "rows": [
                [pv["flip"]["pair"][sid]["name"],
                 str(pv["flip"]["pair"][sid]["isolate_window_stamp"]),
                 str(pv["flip"]["pair"][sid]["share_window_stamp"])]
                for sid in neighbor_seal.FLIP_PAIR_IDS
            ],
        },
        "caliber": caliber,
        "caliber_label": pv["caliber_label"],
        "caliber_source": source,
        "options": pv["options"],
        "cold_start_rule": pv["cold_start_rule"],
        "neighbor_seal": pv,
        "ok": pv["ok"],
    }


def set_seal_caliber(payload: dict) -> dict:
    caliber = (payload or {}).get("caliber")
    neighbor_seal.set_caliber(caliber)
    return seal_caliber_view()


def run_suite() -> dict:
    ok_c, _log_c = _run("run_conj.sh")
    ok_h, _log_h = _run("run_hooks.sh")
    cons = neighbor_seal.consistency_check()
    final = cons["final_read"]
    ok = ok_c and ok_h and cons["consistent"]
    pv = neighbor_seal.page_view(cons["caliber"])
    lines = [
        "波形与综合合取已齐" if ok_c else "波形与综合合取未齐",
        "中途、双路与邻路密封钩子已核" if ok_h else "中途/双路/邻路密封钩子未核齐",
        wave_parse.sim_banner(),
        f"终局口径紧贴：{cons['caliber_label']}（{cons['caliber']}，来源 {cons['source']}）；"
        "冷启动后新进程读到的仍是同一口径。",
        f"三处同口径：{'一致' if cons['consistent'] else '各说各话'}——"
        + "；".join(f"{c['name']}={'过' if c['ok'] else '不过'}" for c in cons["clauses"]),
        f"乙路是否仍算旁听可核：{'是' if final['b_verifiable'] else '否'}——{final['b_verdict']}",
    ]
    return {
        "title": "终局并读",
        "summary": (
            "仿真/综合合取、邻路密封钩与双路钩、三页同口径全部齐备，终局灯亮绿"
            if ok else "终局并读未齐：合取/钩子/口径一致性存在缺口"
        ),
        "lines": lines,
        "table": {
            "headers": ["项", "结果"],
            "rows": [
                ["波形与综合合取（run_conj）", "通过" if ok_c else "失败"],
                ["中途/双路/邻路密封钩子（run_hooks）", "通过" if ok_h else "失败"],
                ["邻路联动口径", f"{cons['caliber_label']} {cons['caliber']}"],
                ["双路旁听/高低边沿/终局并读同口径", "一致" if cons["consistent"] else "不一致"],
                ["乙路是否仍算旁听可核", "是" if final["b_verifiable"] else "否"],
                ["双路皆净对照", "绿灯" if final["clean_control_green"] else "未绿"],
                ["波形条幅", wave_parse.sim_banner()],
            ],
        },
        "caliber": cons["caliber"],
        "caliber_label": cons["caliber_label"],
        "consistency": cons,
        "final_read": final,
        "neighbor_seal": pv,
        "ok": ok,
    }


def guide_view() -> dict:
    return {
        "title": "入门导读",
        "summary": "先看脉册夹具，再拨邻路密封口径看双路旁听与高低边沿，然后跑波形与综合，最后看终局并读",
        "lines": [
            "本观测面只给可读摘要和表格，不展示原始结构包。",
            "主骨是脉宽发生：周期、占空、死区；不要做成片选移位或起止位成帧。",
            "题面只写现象与合取终点，不点名空桩目录。",
            "邻路密封有两面：密封不动（neighbor_isolate）与被串清零（neighbor_share）；"
            "拨到另一面时，甲路故障落乙路高段与低段的清零/保留结论双双互换，选择会落盘，冷启动后保持。",
            "双路皆净对照在两口径下都保持绿灯；两路各自无故障干净推进时旁听数据彼此分开，这条原有规矩不变。",
            "波形巡检与综合晒单是两项独立核验，必须各自亮绿，不能互相替代。",
        ],
        "ok": True,
    }

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"

# 邻路密封四套样本：与 harness.neighbor_seal.SCENARIOS 同名，名册与波形表按同名对应。
_SEAL_NAMES = ("邻障落乙路高端", "邻障落乙路低端", "邻障落死区空隙", "双路皆净对照")


def sim_banner() -> str:
    p = RUNS / "sim.log"
    if not p.exists():
        return "尚未跑波形巡检"
    text = p.read_text(encoding="utf-8", errors="replace")
    if "TB_PASS" in text:
        return "波形巡检已绿"
    return "波形巡检未过"


def _seal_verify() -> dict | None:
    p = RUNS / "seal_verify.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _seal_status_by_name() -> dict[str, str]:
    """四套邻路样本按 seal_verify.json 的逐拍对拍结果给状态。"""
    report = _seal_verify()
    status: dict[str, str] = {}
    if report is None:
        return {n: "邻路待跑" for n in _SEAL_NAMES}
    checks = {c["name"]: c for c in report.get("checks", [])}
    id_by_name = {
        "邻障落乙路高端": "fault_b_high",
        "邻障落乙路低端": "fault_b_low",
        "邻障落死区空隙": "fault_dead_gap",
        "双路皆净对照": "clean_control",
    }
    caliber = report.get("caliber", "")
    label = report.get("caliber_label", "")
    for name, sid in id_by_name.items():
        tags = [f"逐拍对拍 {sid}/neighbor_isolate", f"逐拍对拍 {sid}/neighbor_share"]
        oks = [checks.get(t, {}).get("ok") for t in tags]
        if all(ok is True for ok in oks):
            status[name] = f"邻路已复现（{label or caliber}，双口径对拍绿）"
        elif any(ok is False for ok in oks):
            status[name] = "邻路对拍未过"
        else:
            status[name] = "邻路待跑"
    return status


def scenario_rows() -> list[list[str]]:
    names = (ROOT / "data" / "fixtures" / "scenario_names.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    sim_ok = "已绿" in sim_banner()
    seal_status = _seal_status_by_name()
    rows: list[list[str]] = []
    for i, n in enumerate(names, 1):
        if n in seal_status:
            state = seal_status[n]
        else:
            state = "可核" if sim_ok else "待跑"
        rows.append([str(i), n, state])
    return rows

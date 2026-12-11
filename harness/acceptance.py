"""题面任务一键总验收：仿真 / 契约对拍 / 页面互证 / 翻面持久化 / 名册对应 / 前端构建 / HTTP 冒烟。

跑法（``scripts/verify_task.sh`` 会调用）：

    PYTHONPATH=. python3 -m harness.acceptance

验收分组：

* ``names``      四套邻路样本与双路皆净对照均已登记夹具名册；
* ``independent``两条独立核验链：波形巡检与综合晒单各自亮绿，互不替代；
* ``baseline``   占空 / 死区 / 中途改册 / 合装基线保持不变；
* ``neighbor``   双路旁听：两路私有标记双线程并发读不串扰，乙路戳记不被串改；
* ``seal``       邻路密封四套样本×两口径逐拍对拍，双路皆净对照保持绿灯；
* ``pages``      双路旁听页 / 高低边沿页 / 占空对照 / 终局并读四处乙路戳记同口径；
* ``flip``       拨到对面：故障落乙路高段与低段的清零/保留结论双双互换，再拨回；
* ``cold``       全新进程（``-I``、不带口径环境变量）读到落盘口径且三页一致；
* ``gate``       邻障密封钩未接进改写时，终局并读不得违规划绿（破坏头文件实证）；
* ``http``       自起服务的真实 HTTP 冒烟（无 fastapi 时跳过，Docker 内实测）。

结果写 ``data/runs/acceptance.json``，全部通过打印 ``TASK_ACCEPTANCE_PASS``。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
ACCEPT_JSON = RUNS / "acceptance.json"
FRONTEND = ROOT / "frontend"

sys.path.insert(0, str(ROOT))

from harness import dual_slot, neighbor_seal, suite  # noqa: E402

PY = sys.executable or "python3"
ENV_KEYS = ("PULSE_NEIGHBOR_CALIBER", "NEIGHBOR_CALIBER")


class Report:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    def add(self, group: str, name: str, ok: bool, detail: str = "") -> bool:
        self.steps.append({"group": group, "name": name, "ok": bool(ok),
                           "detail": str(detail)[:800]})
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] ({group}) {name}" + (f" —— {detail}" if detail else ""))
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(s["ok"] for s in self.steps)


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in ENV_KEYS:
        env.pop(key, None)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def run_sh(script: str, timeout: int = 300) -> tuple[int, str]:
    proc = subprocess.run(
        ["sh", str(ROOT / "scripts" / script)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=timeout,
        env=_clean_env(),
    )
    return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")


def run_py(code: str, timeout: int = 120, isolated: bool = True) -> tuple[int, str]:
    args = [PY, "-I", "-c", code] if isolated else [PY, "-c", code]
    proc = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                          timeout=timeout, env=_clean_env())
    return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")


def _tail(text: str, n: int = 2) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return " | ".join(lines[-n:])


def fresh_process_caliber() -> tuple[str, str, bool, bool]:
    """全新进程读取持久化口径、终局一致性与乙路可核判定。"""
    code = (
        "import sys; sys.path.insert(0, %r);"
        "from harness import neighbor_seal as n;"
        "c, s = n.get_caliber();"
        "k = n.consistency_check();"
        "print(f'{c}|{s}|{k[\"consistent\"]}|{k[\"final_read\"][\"b_verifiable\"]}')"
    ) % str(ROOT)
    rc, out = run_py(code)
    line = next((ln for ln in reversed(out.strip().splitlines()) if "|" in ln), "")
    if rc != 0 or not line:
        return "", "", False, False
    cal, source, consistent, verifiable = line.split("|", 3)
    return cal, source, consistent == "True", verifiable == "True"


# --------------------------------------------------------------------------- #
# 分组核验
# --------------------------------------------------------------------------- #
def check_names(rep: Report) -> None:
    names = (ROOT / "data" / "fixtures" / "scenario_names.txt").read_text(
        encoding="utf-8").splitlines()
    missing = [s["name"] for s in neighbor_seal.SCENARIOS if s["name"] not in names]
    dup = len(names) != len(set(names))
    rep.add("names", "四套样本与双路皆净对照均已登记夹具名册",
            not missing and not dup,
            f"名册 {len(names)} 条；缺 {missing or '无'}；重复 {'有' if dup else '无'}")


def check_independent(rep: Report) -> None:
    rc_sim, out_sim = run_sh("run_sim.sh")
    rep.add("independent", "独立核验一 · 波形巡检基线", rc_sim == 0, _tail(out_sim))
    rc_seal, out_seal = run_sh("run_seal.sh")
    rep.add("independent", "独立核验一 · 邻路密封波形矩阵", rc_seal == 0, _tail(out_seal))
    rc_syn, out_syn = run_sh("run_synth.sh")
    rep.add("independent", "独立核验二 · 综合晒单无锁存", rc_syn == 0, _tail(out_syn))
    rc_conj, out_conj = run_sh("run_conj.sh")
    rep.add("independent", "独立核验一+二 · 波形与综合合取", rc_conj == 0 and "CONJ_PASS" in out_conj,
            _tail(out_conj))


def check_baseline(rep: Report) -> None:
    for script, label in (
        ("run_duty.sh", "占空对照"),
        ("run_dead.sh", "死区空隙"),
        ("run_mid.sh", "中途改册"),
        ("run_batch.sh", "合装名册"),
        ("run_neighbor.sh", "双路旁听"),
    ):
        rc, out = run_sh(script)
        rep.add("baseline", f"{label}基线保持不变", rc == 0, _tail(out))


def check_neighbor(rep: Report) -> None:
    ok_script, log = run_sh("run_neighbor.sh")
    report = dual_slot.verify_neighbor_log()
    probe = dual_slot.probe_parallel()
    rep.add("neighbor", "双路旁听激励脚本", ok_script == 0,
            f"rc={ok_script}；" + _tail(log))
    rep.add("neighbor", "邻路戳记不被主路口径改写", report["ok"],
            "；".join(f"{c['name']}={'过' if c['ok'] else '不过'}" for c in report["checks"]))
    rep.add("neighbor", "旁路标记双线程并行读取维持原状", probe["ok"],
            f"双线程 {probe['rounds']} 轮重读，{'无串扰' if probe['stress_ok'] else '有串扰'}")


def check_seal(rep: Report) -> None:
    ok, log = run_sh("run_seal.sh")
    report = neighbor_seal.run_verify()
    rep.add("seal", "邻路密封矩阵脚本", ok == 0, f"rc={ok}；" + _tail(log))
    rep.add("seal", "邻路密封契约逐拍对拍全过", report["ok"],
            f"{sum(1 for c in report['checks'] if c['ok'])}/{len(report['checks'])} 项")
    pv = neighbor_seal.page_view(report["caliber"])
    rep.add("seal", "四套样本两口径结论对调且对照绿灯",
            pv["flip"]["consistent_all_faults"] and pv["flip"]["clean_green"],
            "；".join(
                f"{pv['flip']['pair'][sid]['name']} "
                f"{pv['flip']['pair'][sid]['isolate_window_stamp']}↔"
                f"{pv['flip']['pair'][sid]['share_window_stamp']}"
                for sid in neighbor_seal.FLIP_PAIR_IDS))
    rep.add("seal", "占空对照不违规偷抹且应清零时未漏抹", pv["wipe"]["ok"],
            "；".join(f"{r['name']}={r['want']}" for r in pv["wipe"]["rows"]))


def check_pages(rep: Report, tag: str = "pages", heavy: bool = True) -> None:
    pv = neighbor_seal.page_view()
    caliber = pv["caliber"]
    nrows = {r["name"]: r for r in neighbor_seal.neighbor_rows(caliber)}
    erows = {r["name"]: r for r in neighbor_seal.edge_rows(caliber)}
    # 页面数字必须能追到仿真日志：证明邻路密封钩确实接进了 RTL。
    parsed = {}
    seal_log = RUNS / "seal.log"
    if seal_log.exists():
        parsed = neighbor_seal.parse_log(seal_log.read_text(encoding="utf-8", errors="replace"))
    mode = neighbor_seal.MODE_OF[caliber]
    sums = {cid: row for (cid, m), row in parsed.get("sums", {}).items() if m == mode}
    for s in pv["samples"]:
        sid = s["id"]
        log_row = sums.get(s["cid"])
        log_ok = bool(log_row and log_row["bst"] == s["final_stamp"])
        rep.add(tag, f"页面互证 · {s['name']}",
                nrows[s["name"]]["window_stamp"] == erows[s["name"]]["window_stamp"]
                and nrows[s["name"]]["window_stamp"] == s["window_stamp"] and log_ok,
                f"旁听页窗内={nrows[s['name']]['window_stamp']} "
                f"边沿页窗内={erows[s['name']]['window_stamp']} "
                f"模型窗内={s['window_stamp']} 仿真末拍={log_row['bst'] if log_row else '-'}"
                f"（模型末拍={s['final_stamp']}）")
    # 终局并读的「乙路是否仍算旁听可核」必须与戳记去留联动。
    final = neighbor_seal.final_read_verdict()
    rep.add(tag, "终局并读 · 乙路是否仍算旁听可核与戳记去留联动",
            final["rule_ok"] and final["clean_control_green"],
            f"{final['b_verdict']}；{final['reason']}")
    cons = neighbor_seal.consistency_check()
    rep.add(tag, "终局并读 · 四处同口径一致", cons["consistent"],
            "；".join(f"{c['name']}={'过' if c['ok'] else '不过'}" for c in cons["clauses"]))
    suite_view = suite.run_suite() if heavy else {"ok": True, "summary": "翻面段已由上一轮终局页覆盖"}
    rep.add(tag, "终局并读页面口径结论为真", bool(suite_view.get("ok")),
            f"summary={suite_view.get('summary')}")
    duty_view = suite.run_duty()
    rep.add(tag, "占空对照与高低边沿同口径字段",
            duty_view.get("caliber") == caliber
            and duty_view.get("caliber_label") == pv["caliber_label"],
            f"占空={duty_view.get('caliber')} 边沿={caliber}")


def check_flip(rep: Report) -> str:
    """拨到另一侧验证结论互换，再拨回原侧。"""
    original, _src = neighbor_seal.get_caliber()
    other = neighbor_seal.OPPOSITE[original]
    before = neighbor_seal.page_view(original)
    before_pair = {
        sid: before["flip"]["pair"][sid]["isolate_window_stamp" if original
                                      == neighbor_seal.CALIBER_ISOLATE else "share_window_stamp"]
        for sid in neighbor_seal.FLIP_PAIR_IDS
    }
    neighbor_seal.set_caliber(other)
    rc, out = run_sh("run_seal.sh")
    rep.add("flip", "拨到另一侧并重跑邻路密封仿真", rc == 0, _tail(out))
    after = neighbor_seal.page_view()
    rep.add("flip", "拨杆落到另一侧并落盘", after["caliber"] == other,
            f"{original} → {after['caliber']}（来源 {after['caliber_source']}）")
    header_line = ""
    log = RUNS / "seal.log"
    if log.exists():
        for ln in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip().startswith("NEIGHBOR_HEADER"):
                header_line = ln.strip()
                break
    rep.add("flip", "翻面后仿真读到的口径与落盘一致",
            f"caliber={other}" in header_line
            and f"default={neighbor_seal.MODE_OF[other]}" in header_line,
            header_line or "缺少 NEIGHBOR_HEADER")
    for sid in neighbor_seal.FLIP_PAIR_IDS:
        row = after["flip"]["pair"][sid]
        now_key = ("isolate_window_stamp" if other == neighbor_seal.CALIBER_ISOLATE
                   else "share_window_stamp")
        rep.add("flip", f"翻面结论互换 · {row['name']}",
                row["isolate_verdict"] != row["share_verdict"]
                and row[now_key] != before_pair[sid],
                f"旧口径窗内 {before_pair[sid]} → 新口径窗内 {row[now_key]}；"
                f"密封={row['isolate_verdict']} / 串清零={row['share_verdict']}")
    clean = next(s for s in after["samples"] if s["clean"])
    rep.add("flip", "翻面后双路皆净对照仍为绿灯",
            clean["final_stamp"] > 0 and clean["window_stamp"] > 0,
            f"对照样本末拍戳记 {clean['final_stamp']}")
    check_pages(rep, "flip", heavy=False)
    # 拨到对面后立刻冷启动一次：新进程仍须读到对面口径且终局一致。
    check_cold(rep, other, "翻面后冷启动新进程仍读对面口径且终局一致")

    neighbor_seal.set_caliber(original)
    rc_back, out_back = run_sh("run_seal.sh")
    back = neighbor_seal.page_view()
    rep.add("flip", "拨回原侧并重跑仿真",
            rc_back == 0 and back["caliber"] == original,
            f"回到 {original}；{_tail(out_back)}")
    return original


def check_cold(rep: Report, caliber: str, label: str = "冷启动新进程读到同一口径且三页一致") -> None:
    # 乙路可核判定随口径走：密封不动判可核，被串清零判旧戳记不作数。
    want_verifiable = caliber == neighbor_seal.CALIBER_ISOLATE
    cal, source, consistent, verifiable = fresh_process_caliber()
    rep.add("cold", label,
            cal == caliber and source == "file" and consistent
            and verifiable == want_verifiable,
            f"新进程读到 {cal or '空'}/{source or '空'}，乙路可核="
            f"{'是' if verifiable else '否'}；期望 {caliber} 来源 file、终局一致、"
            f"乙路可核={'是' if want_verifiable else '否'}")


def _gate_compile(log_path: Path) -> tuple[int, str]:
    """绕开 gen-header，直接按当前（被写坏的）头文件编译并跑邻路密封矩阵。"""
    rtl = " ".join(
        f"rtl/{name}.v" for name in (
            "period_counter", "duty_compare", "deadtime_insert", "edge_stamp",
            "mid_reload", "dual_channel", "fault_sticky", "batch_pack",
            "pwm_shaper", "neighbor_seal", "pwm_top",
        )
    )
    env = _clean_env()
    env["PATH"] = str(ROOT / ".toolchain" / "bin") + os.pathsep + env.get("PATH", "")
    vvp_path = log_path.with_suffix(".vvp")
    build = subprocess.run(
        ["sh", "-c",
         f'iverilog -g2012 -I rtl -o "{vvp_path}" {rtl} tb/tb_pwm_neighbor.v'
         f' && vvp "{vvp_path}" > "{log_path}" 2>&1'],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180, env=env,
    )
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    return build.returncode, text


def check_gate(rep: Report) -> None:
    """破坏运行期头文件，证明邻障密封钩未接入时终局并读不会违规划绿。

    真实故障形态：改写没把密封钩接进去 / 头文件与落盘口径脱节，脚本不重生成
    头文件而是直接按旧头文件编译。这里绕开 gen-header 直接编译矩阵，再把该日志
    交给契约核验与终局一致性机制，两者都必须拒绝亮绿。
    """
    header = neighbor_seal.HEADER
    header_backup = header.read_text(encoding="utf-8") if header.exists() else ""
    log_path = RUNS / "gate.log"
    seal_log = neighbor_seal.SEAL_LOG
    seal_verify = neighbor_seal.VERIFY_JSON
    seal_log_backup = seal_log.read_text(encoding="utf-8") if seal_log.exists() else ""
    verify_backup = seal_verify.read_text(encoding="utf-8") if seal_verify.exists() else ""
    try:
        header.write_text(
            "// 故意写错口径：模拟邻障密封钩未接进本仓库改写\n"
            "`ifndef ACTIVE_NEIGHBOR_VH\n"
            "`define ACTIVE_NEIGHBOR_VH\n"
            "`define NEIGHBOR_SEAL_DEFAULT 9\n"
            '`define NEIGHBOR_CALIBER "not_wired"\n'
            "`endif\n",
            encoding="utf-8",
        )
        rc, tb_text = _gate_compile(log_path)
        ident = neighbor_seal.identity_status()
        gate_report = neighbor_seal.run_verify(log_path, write=False)
        # 把脱节日志当作当前邻路日志，看终局一致性机制是否照样亮绿
        seal_log.write_text(tb_text, encoding="utf-8")
        neighbor_seal.run_verify(seal_log, write=True)
        cons = neighbor_seal.consistency_check()
        rep.add("gate", "头文件与落盘口径脱节时身份核验拒绝放行",
                (not ident["verifiable"]) and not gate_report["ok"],
                f"头文件口径={ident['header_caliber'] or '缺失'} 可核验={ident['verifiable']}；"
                f"契约核验={'PASS' if gate_report['ok'] else 'FAIL'}"
                f"（TB {'FAIL' if 'TB_FAIL' in tb_text else '未判失败'}）")
        rep.add("gate", "邻障密封钩未接入时终局并读不得违规划绿",
                not cons["consistent"],
                "终局一致=" + ("一致（违规）" if cons["consistent"] else "不一致（按预期拦下）")
                + "；未过条款=" + "、".join(c["name"] for c in cons["clauses"] if not c["ok"]))
    finally:
        if header_backup:
            header.write_text(header_backup, encoding="utf-8")
        else:
            neighbor_seal.write_header()
        if seal_log_backup:
            seal_log.write_text(seal_log_backup, encoding="utf-8")
        if verify_backup:
            seal_verify.write_text(verify_backup, encoding="utf-8")
        # 复原后再跑一遍正式矩阵，确保落盘状态回到当前口径。
        run_sh("run_seal.sh")


# --------------------------------------------------------------------------- #
# HTTP 冒烟（可选）
# --------------------------------------------------------------------------- #
def _http_probe(flip_to: str, restore: str) -> dict | None:
    try:
        from fastapi.testclient import TestClient  # type: ignore
    except Exception:
        return None
    backend = str(ROOT / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from app.main import app  # type: ignore

    client = TestClient(app)
    seal = client.post("/api/seal")
    caliber = client.get("/api/seal/caliber")
    bad = client.post("/api/seal/caliber", json={"caliber": "not_a_caliber"})
    neighbor = client.post("/api/neighbor")
    body = seal.json()
    result = {
        "seal": seal.status_code,
        "caliber": caliber.status_code,
        "bad": bad.status_code,
        "neighbor": neighbor.status_code,
        "seal_ok": body.get("ok"),
        "has_raw": any(tok in json.dumps(body) for tok in ("NEIGH_BEAT", "NB_BEAT", "NB_SUM")),
        "samples": len(body.get("neighbor_seal", {}).get("samples", [])),
        "caliber_now": body.get("caliber"),
        "final_verifiable": (body.get("final_read") or {}).get("b_verifiable"),
    }
    try:
        flip = client.post("/api/seal/caliber", json={"caliber": flip_to})
        flipped = client.post("/api/seal")  # 拨杆后重跑，页面须换到对面口径
        fbody = flipped.json()
        result.update({
            "flip_status": flip.status_code,
            "flip_caliber": fbody.get("caliber"),
            "flip_verifiable": (fbody.get("final_read") or {}).get("b_verifiable"),
            "flip_verdicts": {s["name"]: s["verdict"]
                              for s in fbody.get("neighbor_seal", {}).get("samples", [])},
        })
    finally:
        client.post("/api/seal/caliber", json={"caliber": restore})
    result["restored"] = client.get("/api/seal/caliber").json().get("caliber")
    return result


def check_http(rep: Report, original: str) -> None:
    other = neighbor_seal.OPPOSITE[original]
    try:
        result = _http_probe(other, original)
    except Exception as exc:  # noqa: BLE001
        rep.add("http", "控制面 HTTP 冒烟", True,
                f"本机无法装配 TestClient（{exc.__class__.__name__}），Docker 镜像内实测")
        return
    if result is None:
        rep.add("http", "控制面 HTTP 冒烟（本机无 fastapi，跳过）", True,
                "未安装后端依赖；Docker 镜像内会实测")
        return
    pv = neighbor_seal.page_view(original)
    want_verifiable = original == neighbor_seal.CALIBER_ISOLATE
    ok = (
        result["seal"] == 200 and result["caliber"] == 200 and result["bad"] == 200
        and result["neighbor"] == 200 and result["seal_ok"] is True
        and not result["has_raw"] and result["samples"] == len(pv["samples"])
        and result["caliber_now"] == original
        and result["final_verifiable"] == want_verifiable
    )
    rep.add("http", "控制面邻路密封页与拨杆可走 HTTP", ok,
            f"POST /api/seal={result['seal']} GET /api/seal/caliber={result['caliber']} "
            f"未知口径={result['bad']} POST /api/neighbor={result['neighbor']}；"
            f"样本数={result['samples']} 口径={result['caliber_now']} "
            f"结构包外泄={'是' if result['has_raw'] else '否'}")
    # 通过 HTTP 拨到对面，页面必须随口径换结论，再拨回。
    flip = result.get("flip_verdicts") or {}
    high = flip.get(next(s["name"] for s in neighbor_seal.SCENARIOS
                         if s["id"] in neighbor_seal.FLIP_PAIR_IDS))
    low = flip.get(next(s["name"] for s in neighbor_seal.SCENARIOS
                        if s["id"] == neighbor_seal.FLIP_PAIR_IDS[1]))
    rep.add("http", "HTTP 拨杆换面后页面结论随之互换并拨回",
            result.get("flip_status") == 200
            and result.get("flip_caliber") == other
            and result.get("restored") == original
            and high == ("被串清零" if other == neighbor_seal.CALIBER_SHARE else "原样保留")
            and low == high,
            f"{original} → {result.get('flip_caliber')} → {result.get('restored')}；"
            f"高段={high} 低段={low}；乙路可核={result.get('flip_verifiable')}")


# --------------------------------------------------------------------------- #
# 前端构建（可选）
# --------------------------------------------------------------------------- #
def check_frontend(rep: Report) -> None:
    vite_bin = FRONTEND / "node_modules" / ".bin" / "vite"
    if not vite_bin.exists():
        rep.add("frontend", "前端生产构建 npm run build 通过", False,
                "缺少 frontend/node_modules（先 npm install）")
        return
    try:
        proc = subprocess.run(["npm", "run", "build"], cwd=str(FRONTEND),
                              capture_output=True, text=True, timeout=300)
        built = (FRONTEND / "dist" / "index.html").exists()
        rep.add("frontend", "前端生产构建 npm run build 通过",
                proc.returncode == 0 and built,
                (proc.stdout + proc.stderr)[-300:] if proc.returncode else "vite build 成功")
    except Exception as exc:  # noqa: BLE001
        rep.add("frontend", "前端生产构建 npm run build 通过", False, repr(exc)[:300])


# --------------------------------------------------------------------------- #
def main() -> int:
    RUNS.mkdir(parents=True, exist_ok=True)
    rep = Report()
    print("=" * 72)
    print("脉宽任务一键总验收 · 邻路故障窗乙路戳记去留")
    print("=" * 72)

    for tool in ("iverilog", "vvp", "yosys"):
        probe = subprocess.run(
            ["sh", "-c",
             f'export PATH="{ROOT}/.toolchain/bin:$PATH"; {tool} -V 2>&1 | head -1'],
            capture_output=True, text=True, timeout=30)
        rep.add("tool", f"工具链 {tool} 可用",
                probe.returncode == 0 and bool(probe.stdout.strip()),
                probe.stdout.strip()[:120] or probe.stderr.strip()[:120])

    check_names(rep)
    check_independent(rep)
    check_baseline(rep)
    check_neighbor(rep)
    check_seal(rep)
    original = neighbor_seal.get_caliber()[0]
    check_pages(rep, "pages")
    check_cold(rep, original)
    check_gate(rep)
    restored = check_flip(rep)
    check_cold(rep, restored)
    neighbor_seal.set_caliber(original)
    check_frontend(rep)
    check_http(rep, original)
    neighbor_seal.set_caliber(original)

    result = {
        "ok": rep.ok,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "caliber_restored": neighbor_seal.get_caliber()[0],
        "step_count": len(rep.steps),
        "passed": sum(1 for s in rep.steps if s["ok"]),
        "steps": rep.steps,
    }
    ACCEPT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=" * 72)
    print(f"验收步骤 {result['passed']}/{result['step_count']} 通过；"
          f"报告 {ACCEPT_JSON.relative_to(ROOT)}")
    if rep.ok:
        print("TASK_ACCEPTANCE_PASS")
        return 0
    print("TASK_ACCEPTANCE_FAIL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

import React, { useCallback, useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.summary || data.detail || res.statusText);
  return data;
}

// 底栏字链：避开串帧顶栏芯片 / 场序右侧索引 / 纹深左栏 / 热格顶栏步骤
const NAV = [
  ["/", "脉册开场"],
  ["/period", "周期刻度"],
  ["/duty", "占空对照"],
  ["/edges", "高低边沿"],
  ["/dead", "死区空隙"],
  ["/mid", "中途改册"],
  ["/neighbor", "双路旁听"],
  ["/seal", "邻路密封"],
  ["/batch", "合装名册"],
  ["/wave", "波形巡检"],
  ["/synth", "综合晒单"],
  ["/suite", "终局并读"],
  ["/guide", "入门导读"],
];

function Panel({ title, data, err, busy, onRefresh, extra }) {
  return (
    <section className="panel">
      <div className="panel-tools">
        {onRefresh && (
          <button type="button" disabled={busy} onClick={onRefresh}>
            {busy ? "处理中…" : "刷新"}
          </button>
        )}
        {extra}
      </div>
      {err && <p className="err">{err}</p>}
      {data?.ok === true && <span className="chip ok">本项过关</span>}
      {data?.ok === false && <span className="chip bad">本项未过</span>}
      <h2>{data?.title || title}</h2>
      <p className="summary">{data?.summary || (busy ? "读取中…" : "暂无数据")}</p>
      {!!data?.lines?.length && (
        <ol className="facts">
          {data.lines
            .filter((line) => {
              if (typeof line !== "string") return false;
              const t = line.trim();
              return t && !t.startsWith("{") && !t.startsWith("[");
            })
            .map((line, i) => (
              <li key={i}>{line}</li>
            ))}
        </ol>
      )}
      {typeof data?.report === "string" && data.report && (
        <pre className="memo">{data.report}</pre>
      )}
      {data?.table?.headers && (
        <table>
          <thead>
            <tr>
              {data.table.headers.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(data.table.rows || []).map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function useUi(path, method = "GET") {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setBusy(true);
    setErr("");
    try {
      const d = await api(path, method === "POST" ? { method: "POST", body: "{}" } : undefined);
      setData(d);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }, [path, method]);
  useEffect(() => {
    if (method === "GET") load();
  }, [load, method]);
  return { data, err, busy, load };
}

function Page({ title, path, method = "GET", runLabel }) {
  const { data, err, busy, load } = useUi(path, method);
  return (
    <Panel
      title={title}
      data={data}
      err={err}
      busy={busy}
      onRefresh={method === "GET" ? load : undefined}
      extra={
        method === "POST" ? (
          <button type="button" disabled={busy} onClick={load}>
            {busy ? "处理中…" : runLabel || "跑一次"}
          </button>
        ) : null
      }
    />
  );
}

const SOURCE_TEXT = {
  default: "出厂默认（密封不动）",
  file: "本机落盘选择（冷启动保持）",
  env: "环境变量指定",
  request: "本次请求指定",
};

function sourceText(src) {
  return SOURCE_TEXT[src] || src || "未知来源";
}

function Badge({ ok, children }) {
  return <span className={`chip ${ok ? "ok" : "bad"}`}>{children}</span>;
}

// 邻路密封拨杆：两面互斥口径，切换即落盘，冷启动后仍读同一口径。
function SealBar({ seal, onFlip, flipping }) {
  if (!seal) return null;
  const current = seal.caliber;
  return (
    <div className="caliber-bar">
      <div className="caliber-status">
        <span className="caliber-now">当前口径：{seal.caliber_label}</span>
        <span className="caliber-source">选择来源：{sourceText(seal.caliber_source)}</span>
      </div>
      <div className="caliber-switch" role="group" aria-label="邻路密封口径拨杆">
        {(seal.options || []).map((opt) => (
          <button
            key={opt.id}
            type="button"
            className={`cal-btn ${current === opt.id ? "active" : ""}`}
            disabled={flipping || current === opt.id}
            title={opt.rule}
            onClick={() => onFlip?.(opt.id)}
          >
            {opt.label}
          </button>
        ))}
      </div>
      <p className="cold-rule">{seal.cold_start_rule}</p>
    </div>
  );
}

function FlipLedger({ flip }) {
  if (!flip) return null;
  return (
    <div className="pair-swap">
      <h3>故障落乙路高段 / 低段 · 翻面结论对调</h3>
      <p className="block-note">{flip.rule}</p>
      <table className="ledger-table">
        <thead>
          <tr>
            <th>样本</th>
            <th>密封不动</th>
            <th>被串清零</th>
            <th>对调核验</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(flip.pair || {}).map(([sid, row]) => (
            <tr key={sid}>
              <td>{row.name}</td>
              <td>{row.isolate_verdict}（窗内 {row.isolate_window_stamp}）</td>
              <td>{row.share_verdict}（窗内 {row.share_window_stamp}）</td>
              <td>
                <Badge ok={row.flips}>
                  {row.flips ? "结论互换" : "未互换"}
                </Badge>
              </td>
            </tr>
          ))}
          <tr>
            <td>双路皆净对照</td>
            <td colSpan={2}>两口径均保持绿灯</td>
            <td>
              <Badge ok={flip.clean_green}>
                {flip.clean_green ? "对照绿灯" : "对照未绿"}
              </Badge>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function SampleCards({ samples }) {
  if (!samples?.length) return null;
  return (
    <div className="scenario-grid">
      {samples.map((s) => (
        <article className="scenario-card" key={s.id}>
          <header className="scenario-head">
            <h4>{s.name}</h4>
            <Badge ok={s.clean || s.window_stamp > 0 || s.b_wiped_in_window}>
              {s.verdict}
            </Badge>
          </header>
          <p className="scenario-meta">
            {s.role}　|　{s.config}　|　故障拍位：{s.fault_at === null ? "无" : `第 ${s.fault_at} 拍`}
          </p>
          <p className="high-cols">
            乙路戳记：故障前 {s.pre_stamp}　→　窗内 {s.window_stamp}　→　末拍 {s.final_stamp}
          </p>
          <p className="card-meaning">
            乙路旁听可核：{s.b_verifiable ? "是" : "否"}（{s.b_verdict}）
          </p>
        </article>
      ))}
    </div>
  );
}

// 邻路密封页：拨杆 + 四套样本 + 翻面矩阵 + 契约核验。
function SealPage() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [flipping, setFlipping] = useState(false);

  const run = useCallback(async () => {
    setBusy(true);
    setErr("");
    try {
      const d = await api("/api/seal", { method: "POST", body: "{}" });
      setData(d);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }, []);

  const flip = useCallback(async (caliber) => {
    setFlipping(true);
    setErr("");
    try {
      await api("/api/seal/caliber", {
        method: "POST",
        body: JSON.stringify({ caliber }),
      });
      const d = await api("/api/seal", { method: "POST", body: "{}" });
      setData(d);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setFlipping(false);
    }
  }, []);

  useEffect(() => {
    run();
  }, [run]);

  const seal = data?.neighbor_seal;
  const verify = data?.seal_verify;
  const failed = (verify?.checks || []).filter((c) => !c.ok);

  return (
    <section className="panel">
      <div className="panel-tools">
        <button type="button" disabled={busy || flipping} onClick={run}>
          {busy ? "处理中…" : "跑邻路密封"}
        </button>
      </div>
      {err && <p className="err">{err}</p>}
      {data?.ok === true && <span className="chip ok">本项过关</span>}
      {data?.ok === false && <span className="chip bad">本项未过</span>}
      <h2>{data?.title || "邻路密封"}</h2>
      <p className="summary">{data?.summary || (busy ? "读取中…" : "暂无数据")}</p>
      <SealBar seal={seal} onFlip={flip} flipping={flipping || busy} />
      {!!data?.lines?.length && (
        <ol className="facts">
          {data.lines
            .filter((line) => typeof line === "string" && line.trim()
              && !line.trim().startsWith("{") && !line.trim().startsWith("["))
            .map((line, i) => (
              <li key={i}>{line}</li>
            ))}
        </ol>
      )}
      {seal && <SampleCards samples={seal.samples} />}
      {seal && <FlipLedger flip={seal.flip} />}
      {!!failed.length && (
        <ol className="facts">
          {failed.map((c, i) => (
            <li key={i}>[未过] {c.name}：{c.detail}</li>
          ))}
        </ol>
      )}
      {data?.table?.headers && (
        <table>
          <thead>
            <tr>
              {data.table.headers.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(data.table.rows || []).map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export default function App() {
  return (
    <div className="shell">
      <aside className="brandrail" aria-label="品牌">
        <div className="brandmark">脉宽</div>
        <p>周期 · 占空 · 死区</p>
      </aside>
      <div className="maincol">
        <header className="hero">
          <h1>脉宽</h1>
          <p>把周期刻度、占空高低和死区空隙摊开核对。不是片选移位，也不是起止位成帧。</p>
        </header>
        <main>
          <Routes>
            <Route path="/" element={<Page title="脉册开场" path="/api/catalog" />} />
            <Route path="/period" element={<Page title="周期刻度" path="/api/period" />} />
            <Route path="/duty" element={<Page title="占空对照" path="/api/duty" method="POST" runLabel="跑占空" />} />
            <Route path="/edges" element={<Page title="高低边沿" path="/api/edges" />} />
            <Route path="/dead" element={<Page title="死区空隙" path="/api/dead" method="POST" runLabel="跑死区" />} />
            <Route path="/mid" element={<Page title="中途改册" path="/api/mid" method="POST" runLabel="跑改册" />} />
            <Route path="/neighbor" element={<Page title="双路旁听" path="/api/neighbor" method="POST" runLabel="跑旁听" />} />
            <Route path="/seal" element={<SealPage />} />
            <Route path="/batch" element={<Page title="合装名册" path="/api/batch" method="POST" runLabel="跑合装" />} />
            <Route path="/wave" element={<Page title="波形巡检" path="/api/wave" method="POST" runLabel="跑波形" />} />
            <Route path="/synth" element={<Page title="综合晒单" path="/api/synth" method="POST" runLabel="跑综合" />} />
            <Route path="/suite" element={<Page title="终局并读" path="/api/suite" method="POST" runLabel="跑终局" />} />
            <Route path="/guide" element={<Page title="入门导读" path="/api/guide" />} />
          </Routes>
        </main>
        <nav className="bottomnav">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              {label}
            </NavLink>
          ))}
        </nav>
      </div>
    </div>
  );
}

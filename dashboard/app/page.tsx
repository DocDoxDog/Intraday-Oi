"use client";

import { CmeLive } from "./cme-live";

import { useCallback, useEffect, useMemo, useState } from "react";

type Data = any;

const nf = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function price(v: unknown) {
  return typeof v === "number" && Number.isFinite(v) ? nf.format(v) : "—";
}

function compact(v: unknown) {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (a >= 1_000) return (v / 1_000).toFixed(1) + "K";
  return v.toFixed(0);
}

function stateLabel(v: unknown) {
  const s = String(v ?? "DATA_INSUFFICIENT").toUpperCase();
  return ({
    CONFIRMED: "ยืนยันแล้ว",
    TRIGGERED: "เข้าโซน • รอ Action",
    TRIGGERED_WAIT_CONFIRMATION: "เข้าโซน • รอ Action",
    ARMED: "รอจังหวะ",
    APPROACHING: "กำลังเข้าโซน",
    IN_ZONE: "อยู่ในโซน • รอ Action",
    WAIT: "WAIT",
    CONDITIONAL: "รอเงื่อนไข",
    DATA_INSUFFICIENT: "ข้อมูลไม่พอ",
    INVALIDATED: "หลุดเงื่อนไข",
    NO_TRADE: "NO TRADE",
  } as Record<string, string>)[s] ?? (s === "UNKNOWN" ? "DATA INSUFFICIENT" : s);
}

function StatePill({ value }: { value: unknown }) {
  const s = String(value ?? "UNKNOWN").toUpperCase();
  return <span className={"pill " + s.toLowerCase()}>{stateLabel(value)}</span>;
}

function ActionStateCard({ label, setup, tone }: { label: string; setup: any; tone: "long" | "short" }) {
  if (!setup) return null;
  return (
    <article className={"action-state-card " + tone}>
      <div><span className="eyebrow">{label}</span><StatePill value={setup.state}/></div>
      <strong>{price(setup.zone_price)}</strong>
      <small>{setup.action ?? setup.event_required ?? "รอ Action"}</small>
    </article>
  );
}

function AuctionPanel({ auction }: { auction: any }) {
  return (
    <section className="panel" id="auction">
      <div className="panel-head"><div><span className="eyebrow">AUCTION / PROFILE</span><h2>Auction</h2></div><span className="source-tag">{auction?.mode ?? "—"}</span></div>
      <div className="metric-list">
        <div><span>POC</span><strong>{price(auction?.poc)}</strong></div>
        <div><span>VAH</span><strong>{price(auction?.vah)}</strong></div>
        <div><span>VAL</span><strong>{price(auction?.val)}</strong></div>
        <div><span>Session High</span><strong>{price(auction?.session_high)}</strong></div>
        <div><span>Session Low</span><strong>{price(auction?.session_low)}</strong></div>
        <div><span>HVN</span><strong>{(auction?.hvn ?? []).map((x: any) => price(x)).join(" • ") || "—"}</strong></div>
        <div><span>LVN</span><strong>{(auction?.lvn ?? []).map((x: any) => price(x)).join(" • ") || "—"}</strong></div>
      </div>
      {auction?.approximation && <div className="context-line">โปรไฟล์เป็น BAR PROXY: ใช้ OHLCV ไม่ใช่ tick-by-tick volume profile</div>}
    </section>
  );
}

function MacroPanel({ macro }: { macro: any }) {
  const series = macro?.series ?? {};
  const item = (key: string) => series[key] ?? {};
  return (
    <section className="panel" id="macro">
      <div className="panel-head"><div><span className="eyebrow">GOLD MACRO STATE</span><h2>{macro?.macro_bias ?? "—"}</h2></div><span className="source-tag">FRED</span></div>
      <div className="metric-list">
        <div><span>Real 10Y</span><strong>{price(item("real_10y").value)} · {item("real_10y").direction ?? "—"}</strong></div>
        <div><span>Nominal 10Y</span><strong>{price(item("nominal_10y").value)} · {item("nominal_10y").direction ?? "—"}</strong></div>
        <div><span>Fed Funds</span><strong>{price(item("policy_rate").value)} · {item("policy_rate").direction ?? "—"}</strong></div>
        <div><span>Broad USD</span><strong>{price(item("broad_usd").value)} · {item("broad_usd").direction ?? "—"}</strong></div>
      </div>
      <div className="context-line">Macro = context/regime ไม่ใช่ intraday entry signal</div>
    </section>
  );
}

function DataClockPanel({ clock }: { clock: any }) {
  const entries = Array.isArray(clock?.entries) ? clock.entries : [];
  return (
    <section className="panel">
      <div className="panel-head"><div><span className="eyebrow">DATA CLOCK</span><h2>Source Freshness</h2></div></div>
      <div className="clock-list">
        {entries.map((x: any) => (
          <div className="clock-row" key={x.name}>
            <div><strong>{x.name}</strong><small>{x.source} · {x.clock}</small></div>
            <StatePill value={x.status}/>
          </div>
        ))}
      </div>
    </section>
  );
}

function PlanCard({ title, tone, setup }: { title: string; tone: "long" | "short"; setup: any }) {
  if (!setup) return null;
  const state = setup.state ?? "DATA_INSUFFICIENT";
  const targets = Array.isArray(setup.targets) ? setup.targets : [];
  const action = setup.action ?? (
    tone === "long"
      ? "รอ Action ฝั่งซื้อในโซน"
      : "รอ Action ฝั่งขายในโซน"
  );
  const risk = setup.risk ?? {};
  const riskBlocked = setup.risk_blocked || risk.status === "NO_TRADE";
  const hasTrigger = setup.trigger != null || setup.entry_reference != null;

  return (
    <article className={"setup-card " + tone}>
      <div className="setup-head">
        <div>
          <span className="eyebrow">{tone === "long" ? "🟢 BUY" : "🔴 SELL"}</span>
          <h3>{title}</h3>
        </div>
        <StatePill value={state}/>
      </div>

      <div className="setup-action">{action}</div>
      {setup.watch_level != null && setup.trigger == null && (
        <div className="setup-watch">เฝ้าระดับ {price(setup.watch_level)} • ยังไกลจากราคาปัจจุบัน</div>
      )}

      {hasTrigger ? (
        <div className="trade-numbers">
          <div><span>เข้าเมื่อ</span><strong>{price(setup.trigger ?? setup.entry_reference)}</strong></div>
          <div><span>SL</span><strong>{price(setup.stop)}</strong></div>
        </div>
      ) : (
        <div className="setup-unavailable">ยังไม่มี Local Action Zone ใกล้ราคาปัจจุบัน → <b>WAIT</b></div>
      )}

      <div className="tp-ladder">
        {[0, 1, 2, 3, 4].map((idx) => (
          <div key={idx} className="tp-row">
            <span>TP{idx + 1}</span>
            <strong>{price(targets[idx])}</strong>
          </div>
        ))}
      </div>

      {riskBlocked && <div className="risk-warn">Risk gate: {risk.reason ? String(risk.reason).replaceAll("_", " ") : "ยังไม่ผ่าน"} → ไม่ฝืนเข้า</div>}
      {Array.isArray(setup.confirmation) && setup.confirmation.length > 0 && (
        <div className="confirm-line">เงื่อนไข: {setup.event_required ?? "Action"}</div>
      )}
    </article>
  );
}

function GammaTable({ gamma }: { gamma: any }) {
  const columns = gamma?.displayColumns?.length ? gamma.displayColumns : (gamma?.columns ?? []).slice(0, 7);
  const matrix = gamma?.matrix ?? [];
  const primary = gamma?.primary ?? [];

  const nearestRows = useMemo(() => {
    const current = Number(gamma?.currentPrice);
    const sorted = [...matrix].sort((a, b) => Math.abs((a.strike ?? 0) - current) - Math.abs((b.strike ?? 0) - current));
    return sorted.slice(0, 28).sort((a, b) => (b.strike ?? 0) - (a.strike ?? 0));
  }, [matrix, gamma?.currentPrice]);

  return (
    <section className="panel gamma-panel" id="gamma">
      <div className="panel-head">
        <div><span className="eyebrow">OPTIONS STRUCTURE</span><h2>Gamma Table</h2></div>
        <span className="source-tag">CME / QuikStrike</span>
      </div>
      <div className="gamma-meta">
        <span>เขียว = +GEX</span><span>แดง = −GEX</span><span>— = ไม่มี source observation</span>
      </div>
      <div className="table-scroll">
        <table className="gamma-matrix">
          <thead><tr><th>Strike</th>{columns.map((c: any) => <th key={c.code}>{c.code}<small>{c.dte != null ? "DTE " + Number(c.dte).toFixed(1) : "DTE —"}</small></th>)}</tr></thead>
          <tbody>
            {nearestRows.map((row: any) => (
              <tr key={String(row.strike)}>
                <th>{price(row.strike)}</th>
                {columns.map((c: any) => {
                  const v = row[c.code];
                  const cls = typeof v !== "number" ? "empty" : v > 0 ? "positive" : v < 0 ? "negative" : "zero";
                  return <td className={cls} key={c.code}>{typeof v === "number" ? (v / 1_000_000).toFixed(1) : "—"}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details className="gamma-detail">
        <summary>ดู Call / Put OI และ GEX ราย Strike</summary>
        <div className="table-scroll">
          <table className="detail-table">
            <thead><tr><th>Strike</th><th>Call OI</th><th>Put OI</th><th>Call GEX</th><th>Put GEX</th><th>Net GEX</th></tr></thead>
            <tbody>
              {primary.slice(0, 35).map((r: any) => (
                <tr key={String(r.strike)}>
                  <th>{price(r.strike)}</th><td>{compact(r.call_oi)}</td><td>{compact(r.put_oi)}</td>
                  <td className={r.call_gex > 0 ? "up" : ""}>{compact(r.call_gex)}</td>
                  <td className={r.put_gex < 0 ? "down" : ""}>{compact(r.put_gex)}</td>
                  <td className={r.net_gex > 0 ? "up" : r.net_gex < 0 ? "down" : ""}>{compact(r.net_gex)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

function LevelRail({ levels }: { levels: any }) {
  const resistance = [
    ["R1", levels.r1], ["R2", levels.r2], ["R3", levels.r3], ["R4", levels.r4],
  ];
  const support = [
    ["S1", levels.s1], ["S2", levels.s2], ["S3", levels.s3], ["S4", levels.s4],
  ];

  return (
    <section className="panel" id="levels">
      <div className="panel-head">
        <div><span className="eyebrow">PRICE MAP</span><h2>Key Levels</h2></div>
        <span className="source-tag">โซน ≠ Entry</span>
      </div>
      <div className="levels-clean">
        <div className="level-block resistance-block">
          <div className="level-label resistance-label">🔴 ต้าน</div>
          {resistance.map(([name, value]) =>
            <div className="level-row resistance" key={name}><span>{name}</span><strong>{price(value)}</strong></div>)}
        </div>

        <div className="mean-block">
          <span className="eyebrow">MEAN</span>
          <strong>{price(levels.pivot)}</strong>
          <small>จุดกึ่งกลางของ Market Map</small>
        </div>

        <div className="level-block support-block">
          <div className="level-label support-label">🟢 รับ</div>
          {support.map(([name, value]) =>
            <div className="level-row support" key={name}><span>{name}</span><strong>{price(value)}</strong></div>)}
        </div>
      </div>
    </section>
  );
}


function Panel({ eyebrow, title, right, children }: { eyebrow: string; title: string; right?: React.ReactNode; children: React.ReactNode }) {
  return <section className="panel"><div className="panel-head"><div><span className="eyebrow">{eyebrow}</span><h2>{title}</h2></div>{right}</div>{children}</section>;
}

function TechnicalPanelFull({ technical }: { technical: any }) {
  return <Panel eyebrow="MULTI-TIMEFRAME TECHNICAL" title="Technical Evidence" right={<StatePill value={technical?.confirmation?.bias ?? technical?.htf}/>}>
    <div className="metric-list"><div><span>HTF</span><strong>{String(technical?.htf ?? "—")}</strong></div><div><span>M15</span><strong>{technical?.m15?.trend ?? "—"}</strong></div><div><span>M5</span><strong>{technical?.m5?.trend ?? "—"}</strong></div></div>
    <details className="system-details"><summary>Full technical evidence</summary><pre className="json-block">{JSON.stringify(technical ?? {},null,2)}</pre></details>
  </Panel>;
}
function OiIntelligencePanel({ oi }: { oi: any }) {
  const t=oi?.totals??{},d=oi?.deltaExposure??{},h=oi?.historyDelta1h??{},shifts=Array.isArray(oi?.migration?.shifts)?oi.migration.shifts.slice(0,10):[];
  return <section className="panel" id="oi"><div className="panel-head"><div><span className="eyebrow">OPEN INTEREST INTELLIGENCE</span><h2>OI / Positioning</h2></div><span className="source-tag">DETERMINISTIC</span></div>
    <div className="metric-grid four">{[["Call OI",compact(t.open_interest_view_call??t.open_interest_call)],["Put OI",compact(t.open_interest_view_put??t.open_interest_put)],["ΔOI Call",compact(t.oi_delta_call)],["ΔOI Put",compact(t.oi_delta_put)],["OI Change Call",compact(t.oi_change_call)],["OI Change Put",compact(t.oi_change_put)],["Churn",compact(t.churn)],["Net Delta",compact(d.net_delta_exposure)]].map(([n,v])=><div className="metric" key={String(n)}><span>{n}</span><strong>{v}</strong></div>)}</div>
    <div className="two-col"><div className="subpanel"><b>1H DELTA</b><div className="metric-list"><div><span>Put</span><strong>{compact(h.oi_put)}</strong></div><div><span>Call</span><strong>{compact(h.oi_call)}</strong></div><div><span>Total</span><strong>{compact(h.oi_total)}</strong></div><div><span>Price</span><strong>{price(h.future_price_change)}</strong></div><div><span>GEX</span><strong>{compact(h.gex_change)}</strong></div><div><span>IV</span><strong>{price(h.vol_change)}</strong></div></div></div>
    <div className="subpanel"><b>OI MIGRATION</b>{shifts.length?<div className="table-scroll"><table><thead><tr><th>Side</th><th>From</th><th>To</th><th>OI</th></tr></thead><tbody>{shifts.map((x:any,i:number)=><tr key={i}><td>{x.side}</td><td>{price(x.from_strike)}</td><td>{price(x.to_strike)}</td><td>{compact(x.estimated_oi)}</td></tr>)}</tbody></table></div>:<p className="muted">No migration hypothesis available.</p>}</div></div>
    <details className="system-details"><summary>Raw OI intelligence evidence</summary><pre className="json-block">{JSON.stringify({deltaExposure:d,flowHypotheses:oi?.flowHypotheses,migration:oi?.migration},null,2)}</pre></details>
    <div className="context-line">OI is positioning evidence; it does not identify aggressor side by itself.</div>
  </section>;
}
function NewsEvidencePanel({ news, intelligence }: { news: any[]; intelligence: any }) {
  const ranked = Array.isArray(intelligence?.primary_stories) && intelligence.primary_stories.length
    ? intelligence.primary_stories
    : (news ?? []);
  const top = ranked[0];
  return <section className="panel" id="news">
    <div className="panel-head">
      <div><span className="eyebrow">NEWS / MACRO CALENDAR</span><h2>Recent Evidence</h2></div>
      <span className="source-tag">{top?.impact_tier ?? "—"} · {intelligence?.total_items ?? news?.length ?? 0} items</span>
    </div>
    {top && <div className="preferred-plan">
      <span className="eyebrow">TOP MARKET-RELEVANT STORY</span>
      <strong>{top.headline ?? "Untitled"}</strong>
      <small>
        Score {top.news_score ?? "—"} · {top.gold_bias ?? "—"} ·
        {top.cross_source_confirmed ? " cross-source confirmed" : " single-source"}
      </small>
      <small>{top.why_it_matters ?? "Headline is context; wait for price/flow response."}</small>
    </div>}
    <div className="news-list">
      {ranked.slice(0, 12).map((x:any,i:number) => <article className="news-item" key={x.url ?? x.external_id ?? i}>
        <div>
          <span className="eyebrow">{x.source ?? "SOURCE"} · {x.published_at ?? "time unknown"} · {x.impact_tier ?? "CONTEXT"}</span>
          <strong>{x.headline ?? x.title ?? "Untitled"}</strong>
          <small>{x.why_it_matters ?? ""}</small>
        </div>
        {x.url && <a href={x.url} target="_blank" rel="noreferrer">OPEN ↗</a>}
      </article>)}
    </div>
  </section>;
}
function HistoricalEvidencePanel({ memory, comparison }: { memory: any; comparison: any }) {
  const horizons=memory?.horizons??{};
  return <section className="panel" id="history"><div className="panel-head"><div><span className="eyebrow">HISTORICAL MEMORY</span><h2>Multi-Timeframe Context</h2></div><span className="source-tag">{memory?.status??"—"}</span></div><div className="metric-grid four">{Object.entries(horizons).map(([k,v]:any)=><div className="metric" key={k}><span>{k}</span><strong>{v?.bars??0} bars</strong></div>)}</div><div className="metric-grid four"><div className="metric"><span>Today Price Δ</span><strong>{price(comparison?.today_price_change)}</strong></div><div className="metric"><span>Today OI Δ</span><strong>{compact(comparison?.today_oi_change)}</strong></div><div className="metric"><span>Today GEX Δ</span><strong>{compact(comparison?.today_gex_change)}</strong></div><div className="metric"><span>Yesterday Price Δ</span><strong>{price(comparison?.yesterday_price_change)}</strong></div></div><details className="system-details"><summary>Historical memory detail</summary><pre className="json-block">{JSON.stringify(memory??{},null,2)}</pre></details></section>;
}
function MediaEvidencePanel({ media }: { media: any }) {
  const items=[["Compact Gamma",media?.gammaTableUrl],["Full Gamma",media?.gammaTableFullUrl]];
  return <section className="panel"><div className="panel-head"><div><span className="eyebrow">MEDIA / SNAPSHOT</span><h2>Generated Assets</h2></div></div><div className="media-grid">{items.map(([name,url])=><div className="media-card" key={String(name)}>{url?<><img src={String(url)} alt={String(name)}/><a href={String(url)} target="_blank" rel="noreferrer">OPEN IMAGE ↗</a></>:<span>No archived asset</span>}</div>)}</div></section>;
}


function MultiDomainPanel({ data }: { data: any }) {
  const md=data?.multiDomain ?? {};
  const candidates=Array.isArray(md.strategy_candidates)?md.strategy_candidates:[];
  return <section className="panel" id="multi-domain"><div className="panel-head"><div><span className="eyebrow">MULTI-DOMAIN ENGINE</span><h2>Strategy Intelligence</h2></div><span className="source-tag">{candidates.length} candidates</span></div>
    <div className="metric-grid four"><div className="metric"><span>Macro Regime</span><strong>{md.macro?.regime ?? "—"}</strong></div><div className="metric"><span>Microeconomics</span><strong>{md.microeconomics?.status ?? "—"}</strong></div><div className="metric"><span>Psychology</span><strong>{md.psychology?.status ?? "—"}</strong></div><div className="metric"><span>Quant</span><strong>{md.quant?.status ?? "—"}</strong></div></div>
    {candidates.length>0&&<div className="candidate-grid">{candidates.slice(0,12).map((x:any,i:number)=><article className="candidate-card" key={x.id??x.strategy??i}><span className="eyebrow">{x.strategy??x.id??"CANDIDATE"}</span><strong>{x.direction??x.action??"—"}</strong><small>{x.score!=null?"Score "+x.score:""} {x.status??""}</small><p>{x.reason??x.rationale??""}</p></article>)}</div>}
    <details className="system-details"><summary>Full multi-domain evidence</summary><pre className="json-block">{JSON.stringify(md,null,2)}</pre></details>
  </section>;
}
function MarketFlowPanel({ data }: { data: any }) {
  const f=data?.marketFlow??{}; const nodes=Array.isArray(f.nodes)?f.nodes:[]; const path=f.path??{};
  return <section className="panel" id="market-flow"><div className="panel-head"><div><span className="eyebrow">MARKET FLOW ENGINE</span><h2>Structural Path</h2></div><span className="source-tag">{f.status??"—"}</span></div>
    <div className="metric-grid four"><div className="metric"><span>Market Read</span><strong>{f.market_read??"—"}</strong></div><div className="metric"><span>Flow Read</span><strong>{f.flow_read??"—"}</strong></div><div className="metric"><span>Nodes</span><strong>{nodes.length}</strong></div><div className="metric"><span>Transitions</span><strong>{path.transitions?.length??path.transition_count??"—"}</strong></div></div>
    {nodes.length>0&&<div className="flow-timeline">{nodes.slice(0,16).map((n:any,i:number)=><div className="flow-node" key={n.id??i}><span>{i+1}</span><div><b>{n.type??n.kind??"NODE"}</b><strong>{n.label??n.name??"—"}</strong><small>{n.price!=null?price(n.price):""} {n.state??""}</small></div></div>)}</div>}
    <details className="system-details"><summary>Structural path / price memory</summary><pre className="json-block">{JSON.stringify({path,price_memory:data.priceMemory},null,2)}</pre></details>
  </section>;
}
function MarketStatePanel({ data }: { data: any }) {
  return <section className="panel" id="state"><div className="panel-head"><div><span className="eyebrow">CANONICAL MARKET STATE</span><h2>Deterministic State</h2></div><span className="source-tag">SOURCE OF TRUTH</span></div>
    <div className="metric-grid four"><div className="metric"><span>CFD Complete</span><strong>{String(data.marketState?.cfd_complete??"—")}</strong></div><div className="metric"><span>1H</span><strong>{String(data.marketState?.history_1h??"—")}</strong></div><div className="metric"><span>Today</span><strong>{String(data.marketState?.today??"—")}</strong></div><div className="metric"><span>Yesterday</span><strong>{String(data.marketState?.yesterday??"—")}</strong></div></div>
    <details className="system-details"><summary>Full canonical market state</summary><pre className="json-block">{JSON.stringify(data.marketState??{},null,2)}</pre></details>
  </section>;
}
function EvidenceRegistryPanel({ data }: { data: any }) {
  const raw=data?.rawSeries??{}; const keys=Object.keys(raw);
  return <section className="panel" id="evidence"><div className="panel-head"><div><span className="eyebrow">EVIDENCE REGISTRY</span><h2>Everything in Snapshot</h2></div><span className="source-tag">{keys.length} data blocks</span></div>
    <div className="evidence-key-grid">{keys.map(k=><details className="evidence-key" key={k}><summary>{k}</summary><pre className="json-block">{JSON.stringify(raw[k],null,2)}</pre></details>)}</div>
  </section>;
}


function MarketCanvas({ data }: { data: any }) {
  const bars = Array.isArray(data?.marketBars) ? data.marketBars : [];
  const market = data?.market ?? {};
  const cme = data?.cme ?? {};
  const levels = data?.levels ?? {};
  const gamma = data?.gamma ?? {};
  const W = 980, H = 410, L = 54, R = 18, T = 24, B = 42;
  const closes = bars.map((b:any) => Number(b.close)).filter(Number.isFinite);
  const highs = bars.map((b:any) => Number(b.high)).filter(Number.isFinite);
  const lows = bars.map((b:any) => Number(b.low)).filter(Number.isFinite);
  const fallback = Number(market.cfd ?? market.spot ?? market.futures);
  const ref = Number.isFinite(fallback) ? fallback : (closes.at(-1) ?? 0);
  const sdBands = (cme.expected ?? []).filter((b:any) => Number.isFinite(Number(b.lowerCfd ?? b.lower)) && Number.isFinite(Number(b.upperCfd ?? b.upper)));
  const outer = [...sdBands].sort((a:any,b:any)=>(Number(b.upperCfd??b.upper)-Number(b.lowerCfd??b.lower))-(Number(a.upperCfd??a.upper)-Number(a.lowerCfd??a.lower)))[0];
  const outerLo = Number(outer?.lowerCfd ?? outer?.lower);
  const outerHi = Number(outer?.upperCfd ?? outer?.upper);
  const pad = Number.isFinite(outerLo) && Number.isFinite(outerHi) ? Math.max((outerHi-outerLo)*0.06, 1) : Math.max(ref*0.012, 8);
  const lo = Math.min(lows.length ? Math.min(...lows) : ref-pad, Number.isFinite(outerLo) ? outerLo-pad : ref-pad);
  const hi = Math.max(highs.length ? Math.max(...highs) : ref+pad, Number.isFinite(outerHi) ? outerHi+pad : ref+pad);
  const x = (i:number) => L + (bars.length <= 1 ? 0 : i/(bars.length-1))*(W-L-R);
  const y = (v:number) => T + (hi-v)/(hi-lo)*(H-T-B);
  const bodyW = Math.max(2, Math.min(7, (W-L-R)/Math.max(bars.length,1)*0.68));
  const last = bars.at(-1);
  const lastPrice = Number(last?.close ?? ref);
  const wall = (v:any) => Number(v);
  const lines = [
    {label:"CALL WALL", value:wall(levels.callWall), cls:"canvas-call"},
    {label:"PUT WALL", value:wall(levels.putWall), cls:"canvas-put"},
    {label:"MEAN", value:wall(levels.pivot), cls:"canvas-mean"},
  ].filter((z:any)=>Number.isFinite(z.value) && z.value>=lo && z.value<=hi);
  const grid = [0.25,0.5,0.75].map(q=>lo+(hi-lo)*q);
  const timeLabel=(v:any)=>v?new Date(v).toLocaleTimeString("th-TH",{hour:"2-digit",minute:"2-digit"}):"";
  if (!bars.length) return <section className="terminal-canvas panel"><div className="panel-head"><div><span className="eyebrow">MARKET CANVAS</span><h2>Price Structure</h2></div><span className="source-tag">NO M5 BARS</span></div><div className="canvas-empty">ยังไม่มี M5 OHLCV สำหรับ Market Canvas</div></section>;
  return (
    <section className="terminal-canvas panel" id="market-canvas">
      <div className="panel-head">
        <div><span className="eyebrow">MARKET CANVAS · M5</span><h2>Price Structure / Liquidity Map</h2></div>
        <span className="source-tag">{bars.length} bars · {data.marketBarsAsOf ? new Date(data.marketBarsAsOf).toLocaleString("th-TH",{timeZone:"Asia/Bangkok",hour:"2-digit",minute:"2-digit",day:"2-digit",month:"short"})+" ICT" : "—"}</span>
      </div>
      <div className="canvas-headline">
        <div><span>LAST</span><strong>{price(lastPrice)}</strong></div>
        <div><span>RANGE</span><strong>{price(Math.max(...highs)-Math.min(...lows))}</strong></div>
        <div><span>1D EXPECTED</span><strong>{sdBands.find((b:any)=>String(b.title).startsWith("1")) ? price(Number(sdBands.find((b:any)=>String(b.title).startsWith("1"))?.lowerCfd ?? sdBands.find((b:any)=>String(b.title).startsWith("1"))?.lower))+" — "+price(Number(sdBands.find((b:any)=>String(b.title).startsWith("1"))?.upperCfd ?? sdBands.find((b:any)=>String(b.title).startsWith("1"))?.upper)) : "—"}</strong></div>
        <div><span>GAMMA</span><strong className={Number(gamma?.zones?.net_gex ?? data.cme?.gamma?.net)<0?"down":"up"}>{compact(data.cme?.gamma?.net ?? data.oi?.gex?.net_gex)}</strong></div>
      </div>
      <div className="canvas-scroll">
        <svg className="market-svg" viewBox={"0 0 "+W+" "+H} role="img" aria-label="XAUUSD M5 price structure with expected range and gamma walls">
          {grid.map((v,i)=><g key={"g"+i}><line className="canvas-grid" x1={L} x2={W-R} y1={y(v)} y2={y(v)}/><text className="canvas-axis" x={L-8} y={y(v)+3} textAnchor="end">{price(v)}</text></g>)}
          {sdBands.map((b:any,i:number)=>{
            const a=Number(b.lowerCfd ?? b.lower), z=Number(b.upperCfd ?? b.upper);
            if(!Number.isFinite(a)||!Number.isFinite(z)||a<lo||z>hi) return null;
            return <g key={"sd"+i}><rect className={"canvas-sd sd-"+i} x={L} y={y(z)} width={W-L-R} height={Math.max(1,y(a)-y(z))}/><text className="canvas-band-label" x={W-R-4} y={y(z)+12} textAnchor="end">{b.title ?? (i+1)+" SD"}</text></g>;
          })}
          {lines.map((l:any)=><g key={l.label}><line className={"canvas-level "+l.cls} x1={L} x2={W-R} y1={y(l.value)} y2={y(l.value)}/><text className="canvas-level-label" x={W-R-5} y={y(l.value)-5} textAnchor="end">{l.label} {price(l.value)}</text></g>)}
          {bars.map((b:any,i:number)=>{
            const o=Number(b.open),h=Number(b.high),l=Number(b.low),cl=Number(b.close);
            const up=cl>=o, cx=x(i), top=y(Math.max(o,cl)), bot=y(Math.min(o,cl));
            return <g key={String(b.time)+i}><line className={up?"candle-wick up":"candle-wick down"} x1={cx} x2={cx} y1={y(h)} y2={y(l)}/><rect className={up?"candle-body up":"candle-body down"} x={cx-bodyW/2} y={top} width={bodyW} height={Math.max(1,bot-top)} rx="1"/></g>;
          })}
          {Number.isFinite(lastPrice)&&<><line className="canvas-last" x1={L} x2={W-R} y1={y(lastPrice)} y2={y(lastPrice)}/><rect className="canvas-last-tag" x={W-R-78} y={y(lastPrice)-10} width="74" height="18" rx="4"/><text className="canvas-last-text" x={W-R-41} y={y(lastPrice)+3} textAnchor="middle">{price(lastPrice)}</text></>}
          {[0,Math.floor((bars.length-1)/2),bars.length-1].map((i)=><text className="canvas-axis" key={"t"+i} x={x(i)} y={H-12} textAnchor={i===0?"start":i===bars.length-1?"end":"middle"}>{timeLabel(bars[i]?.time)}</text>)}
        </svg>
      </div>
      <div className="canvas-legend"><span><i className="legend-candle up"/> Up</span><span><i className="legend-candle down"/> Down</span><span><i className="legend-line call"/> Call Wall</span><span><i className="legend-line put"/> Put Wall</span><span><i className="legend-line mean"/> Mean</span><span>SD = expected envelope, not support/resistance</span></div>
    </section>
  );
}

function ExpiryIntelligence({ data }: { data: any }) {
  const c = data?.cme ?? {};
  const term = Array.isArray(c.ivTerm) ? c.ivTerm.filter((x:any) => Number.isFinite(Number(x?.iv))) : [];
  const maxPain = Number(c.maxPain);
  const concentration = c.concentration ?? {};
  const calls = Array.isArray(c.walls?.calls) ? c.walls.calls.slice(0,3) : [];
  const puts = Array.isArray(c.walls?.puts) ? c.walls.puts.slice(0,3) : [];
  return <section className="panel expiry-panel" id="expiry">
    <div className="panel-head">
      <div><span className="eyebrow">EXPIRY / OPTIONS TERM STRUCTURE</span><h2>Expiry Intelligence</h2></div>
      <span className="source-tag">{term.length ? term.length + " expiries" : "NO TERM SOURCE"}</span>
    </div>
    <div className="expiry-grid">
      <div className="expiry-summary">
        <span>MAX PAIN · CURRENT CHAIN</span>
        <strong>{Number.isFinite(maxPain) ? price(maxPain) : "—"}</strong>
        <small>single-chain calculation · not a directional target</small>
      </div>
      <div className="expiry-summary">
        <span>OI INSIDE WEEKLY ±1σ</span>
        <strong>{Number.isFinite(Number(concentration.pct)) ? Number(concentration.pct).toFixed(1)+"%" : "—"}</strong>
        <small>{Number.isFinite(Number(concentration.low)) && Number.isFinite(Number(concentration.high)) ? price(concentration.low)+" — "+price(concentration.high) : "No range source"}</small>
      </div>
      <div className="expiry-summary">
        <span>CALL OI WALLS</span>
        <strong>{calls.length ? calls.map((x:any)=>price(x.strike)).join(" · ") : "—"}</strong>
        <small>ranked by current-chain OI</small>
      </div>
      <div className="expiry-summary">
        <span>PUT OI WALLS</span>
        <strong>{puts.length ? puts.map((x:any)=>price(x.strike)).join(" · ") : "—"}</strong>
        <small>ranked by current-chain OI</small>
      </div>
    </div>
    <div className="term-table">
      <div className="term-head"><span>EXPIRY</span><span>DTE</span><span>IV</span><span>STATE</span></div>
      {term.slice(0,8).map((x:any,i:number) => {
        const iv=Number(x.iv), prev=i>0?Number(term[i-1].iv):NaN;
        const slope=Number.isFinite(prev)?iv-prev:NaN;
        return <div className="term-row" key={x.code ?? i}>
          <strong>{x.code ?? "EXPIRY "+(i+1)}</strong>
          <span>{Number.isFinite(Number(x.dte)) ? Number(x.dte).toFixed(1) : "—"}</span>
          <span>{iv.toFixed(2)}%</span>
          <b className={Number.isFinite(slope) ? (slope>=0 ? "up" : "down") : ""}>{Number.isFinite(slope) ? (slope>=0?"+":"")+slope.toFixed(2)+" vol" : "BASE"}</b>
        </div>;
      })}
    </div>
    <div className="context-line">Max Pain / OI concentration ใช้เป็น positioning context เท่านั้น; ไม่ใช้เป็น directional signal โดยลำพัง</div>
  </section>;
}

function ActionableSignalCard({ data }: { data: any }) {
  const regime=data?.regime??{}, trade=data?.trade??{}, gamma=data?.cme?.gamma??{}, levels=data?.levels??{};
  const flow=data?.flow??{}, technical=data?.technical??{};
  const bias=String(regime.bias??"WAIT").toUpperCase();
  const tone=bias.includes("SELL")||bias.includes("BEAR")?"short":bias.includes("BUY")||bias.includes("BULL")?"long":"neutral";
  const setup=trade.preferredSetup ?? "WAIT";
  const state=trade.status ?? regime.status ?? "DATA_INSUFFICIENT";
  const gammaValue=Number(gamma.net);
  const gammaState=Number.isFinite(gammaValue)?(gammaValue<0?"NEGATIVE":"POSITIVE"):"DATA INSUFFICIENT";
  const current=Number(data?.market?.cfd ?? data?.market?.futures);
  const callWall=Number(gamma.callWall);
  const putWall=Number(gamma.putWall);
  const nextWall=Number.isFinite(current)
    ? [callWall,putWall].filter((v:number)=>Number.isFinite(v)&&v!==current).sort((a:number,b:number)=>Math.abs(a-current)-Math.abs(b-current))[0]
    : NaN;
  const evidence=[
    ["HTF",technical.htf],
    ["Gamma",gammaState],
    ["Flow",flow.status],
    ["Location",levels.location],
  ].filter((x:any)=>x[1]!==null&&x[1]!==undefined&&x[1]!=="—");
  return <section className={"signal-card panel "+tone} id="signal">
    <div className="signal-main">
      <div className="signal-title"><span className="eyebrow">ACTIONABLE MARKET STATE</span><h2>{setup}</h2><StatePill value={state}/></div>
      <div className="signal-bias">{bias}</div>
      <p>{regime.overview || regime.what || "ยังไม่มี market narrative ที่เพียงพอ"}</p>
    </div>
    <div className="signal-evidence">
      <div className="signal-evidence-head"><span>LIVE EVIDENCE</span><strong>{evidence.length}/4</strong></div>
      {evidence.map((x:any)=><div className="signal-evidence-row" key={x[0]}><span>{x[0]}</span><strong>{String(x[1])}</strong></div>)}
      <div className="signal-note">นี่คือ market state ไม่ใช่ probability ของการชนะเทรด</div>
    </div>
    <div className="signal-plan">
      <span className="eyebrow">TACTICAL MAP</span>
      <div><span>BUY</span><strong>{price(levels.localActionSupport)}</strong><small>support action</small></div>
      <div><span>SELL</span><strong>{price(levels.localActionResistance)}</strong><small>resistance action</small></div>
      <div><span>NEXT WALL</span><strong>{price(nextWall)}</strong><small>nearest visible Gamma wall</small></div>
    </div>
  </section>;
}

function VolatilityLab({ data }: { data: any }) {
  const c=data?.cme??{}, expected=Array.isArray(c.expected)?c.expected:[], iv=c.iv?.atm, rv=c.realized?.rv, vrp=c.realized?.vrp;
  const rows=expected.map((b:any,i:number)=>({
    label:b.title??(i+1)+" SD",
    low:Number(b.lowerCfd??b.lower),
    high:Number(b.upperCfd??b.upper),
    width:Number(b.upperCfd??b.upper)-Number(b.lowerCfd??b.lower),
  })).filter((r:any)=>Number.isFinite(r.low)&&Number.isFinite(r.high));
  return <section className="panel volatility-lab" id="volatility-lab">
    <div className="panel-head"><div><span className="eyebrow">VOLATILITY / DISTRIBUTION</span><h2>Expected Move Lab</h2></div><span className="source-tag">{c.expectedSource==="source"?"SOURCE RANGE":"MODEL RANGE"}</span></div>
    <div className="vol-kpis"><div><span>ATM IV</span><strong>{Number.isFinite(Number(iv))?Number(iv).toFixed(2)+"%":"—"}</strong></div><div><span>REALIZED</span><strong>{Number.isFinite(Number(rv))?Number(rv).toFixed(2)+"%":"—"}</strong></div><div><span>IV − RV</span><strong>{Number.isFinite(Number(vrp))?(Number(vrp)>=0?"+":"")+Number(vrp).toFixed(2):"—"}</strong></div><div><span>SKEW 25Δ</span><strong>{Number.isFinite(Number(c.iv?.skew25))?(Number(c.iv.skew25)>=0?"+":"")+Number(c.iv.skew25).toFixed(2):"—"}</strong></div></div>
    <div className="distribution-rail">
      {rows.map((r:any,i:number)=><div className="distribution-row" key={r.label}><span>{r.label}</span><div className="distribution-track"><i style={{left:"0%",right:"0%"}}/><b style={{left:"50%",width:"100%"}}/></div><strong>{price(r.low)} — {price(r.high)}</strong></div>)}
    </div>
    <div className="context-line">SD เป็น expected-price envelope จาก IV/expiry หรือ source range — ไม่ตีความเป็น support/resistance และไม่มีการสร้าง touch/finish probability โดยไม่มี distribution source</div>
  </section>;
}

export default function Dashboard() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/market", { cache: "no-store" });
      const json = await res.json();
      if (!res.ok || json.status === "ERROR") throw new Error(json.error ?? "โหลดข้อมูลไม่สำเร็จ");
      setData(json);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "โหลดข้อมูลไม่สำเร็จ");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const id = window.setInterval(load, 30_000);
    return () => window.clearInterval(id);
  }, [load]);

  if (loading && !data) return <main className="shell"><div className="loading">กำลังโหลด Market State…</div></main>;
  if (error && !data) return <main className="shell"><div className="error-card"><b>Dashboard ยังอ่านข้อมูลไม่ได้</b><span>{error}</span></div></main>;
  if (!data) return null;

  const market = data.market ?? {};
  const regime = data.regime ?? {};
  const levels = data.levels ?? {};
  const trade = data.trade ?? {};
  const gamma = data.gamma ?? {};
  const isBear = String(regime.bias).toUpperCase().includes("SELL") || String(regime.bias).toUpperCase().includes("BEAR");
  const atmIv = (() => {
    const direct = Number(data.cme?.iv?.atm);
    if (Number.isFinite(direct)) return direct;
    const rows = Array.isArray(gamma.primary) ? gamma.primary : [];
    const current = Number(gamma.currentPrice ?? market.cfd ?? market.futures);
    if (!Number.isFinite(current) || !rows.length) return null;
    const row = [...rows].sort((a: any, b: any) =>
      Math.abs(Number(a.strike ?? 0) - current) - Math.abs(Number(b.strike ?? 0) - current)
    )[0];
    const vals = [Number(row?.call_iv), Number(row?.put_iv)].filter(Number.isFinite);
    return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  })();
  const updated = data.observedAt
    ? new Date(data.observedAt).toLocaleString("th-TH", { timeZone: "Asia/Bangkok", hour: "2-digit", minute: "2-digit", day: "2-digit", month: "short" })
    : "—";

  return (
    <main className="shell">
      <header className="topbar">
        <div><div className="brand"><span className="brand-dot" /> GOLD MARKET INTELLIGENCE</div><div className="subbrand">CME • OI • GAMMA • ORDER FLOW • MARKET STRUCTURE {data.stale ? "• STALE SNAPSHOT" : ""}</div></div>
        <button className="refresh" onClick={load} aria-label="Refresh">↻</button>
      </header>

      <section className="market-tape" aria-label="Live market tape">
        <div className="tape-main"><span className="live-dot" /> LIVE <b>XAUUSD</b></div>
        <div><span>SPOT</span><strong>{price(market.spot)}</strong></div>
        <div><span>FUTURES</span><strong>{price(market.futures)}</strong></div>
        <div><span>BASIS</span><strong className={Number(market.basis) >= 0 ? "up" : "down"}>{market.basis != null ? (market.basis >= 0 ? "+" : "") + price(market.basis) : "—"}</strong></div>
        <div><span>ATM IV</span><strong>{atmIv != null ? atmIv.toFixed(2) + "%" : "—"}</strong></div>
        <div><span>DTE</span><strong>{market.dte != null ? Number(market.dte).toFixed(1) : "—"}</strong></div>
        <div className="tape-updated"><span>UPDATED</span><strong>{updated} ICT</strong></div>
      </section>

      <section className="hero">
        <div className="hero-main">
          <span className="eyebrow">FUTURES {market.contract ?? "GC"}</span>
          <div className="hero-price">{price(market.cfd ?? market.futures)}</div>
          <div className="hero-sub"><span>Futures {price(market.futures)}</span><span>Spot {price(market.spot)}</span><span>Basis {market.basis != null ? (market.basis >= 0 ? "+" : "") + price(market.basis) : "—"}</span></div>
        </div>
        <div className={"regime-card " + (isBear ? "bear" : "bull")}>
          <span className="eyebrow">MARKET REGIME</span><strong>{regime.bias ?? "WAIT"}</strong><StatePill value={trade.status ?? regime.status}/><small>{regime.marketRegime ?? "—"}</small>
        </div>
      </section>

      <nav className="quick-nav"><a href="#market-canvas">Canvas</a><a href="#signal">Signal</a><a href="#action">Action</a><a href="#volatility-lab">Vol</a><a href="#oi">OI</a><a href="#gamma">Gamma</a><a href="#technical">Technical</a><a href="#levels">Levels</a><a href="#plan">Trade</a><a href="#market-flow">Flow</a><a href="#multi-domain">Multi-Domain</a><a href="#macro">Macro</a><a href="#auction">Auction</a><a href="#history">History</a><a href="#news">News</a><a href="#state">State</a><a href="#evidence">Evidence</a></nav>

      <div className="terminal-top-grid">
        <MarketCanvas data={data}/>
        <ActionableSignalCard data={data}/>
      </div>
      <VolatilityLab data={data}/>
      <CmeLive data={data}/>\n      <ExpiryIntelligence data={data}/>

      <section className="panel action-panel" id="action">
        <div className="panel-head"><div><span className="eyebrow">DECISION LAYER</span><h2>Nearby Action</h2></div><span className="source-tag">{levels.localDistanceMode === "ATR" ? `ATR × ${levels.localMaxAtr ?? "—"}` : "Fallback distance"} • ไม่ไล่ราคา</span></div>
        <div className="action-grid">
          <div className="action-zone long"><span>🟢 BUY — เบรกต้าน</span><strong>{price(levels.localActionResistance)}</strong><small>Break → Hold → Retest → Buy</small></div>
          <div className="action-zone support"><span>🟢 BUY — รับด้านล่าง</span><strong>{price(levels.localActionSupport)}</strong><small>Support → Reaction → Buy</small></div>
          <div className="action-zone short"><span>🔴 SELL — ต้านไม่ผ่าน</span><strong>{price(levels.localActionResistance)}</strong><small>Retest → Reject → Sell</small></div>
          <div className="action-zone short"><span>🔴 SELL — หลุดแนวรับ</span><strong>{price(levels.localActionSupport)}</strong><small>Break → Retest Fail → Sell</small></div>
        </div>
        <div className="action-note">โซนด้านบนคือ Local Action รอบราคาปัจจุบัน — ระดับไกลยังอยู่ใน Key Levels และไม่ถูกใช้เป็น Entry ทันที</div>
        <div className="action-state-grid">
          <ActionStateCard label="BUY — BREAKOUT / RECLAIM" setup={data.actionZones?.setups?.breakout_retest_long} tone="long"/>
          <ActionStateCard label="BUY — SUPPORT REACTION" setup={data.actionZones?.setups?.reversal_long} tone="long"/>
          <ActionStateCard label="SELL — RESISTANCE REJECTION" setup={data.actionZones?.setups?.reversal_short} tone="short"/>
          <ActionStateCard label="SELL — SUPPORT BREAKDOWN" setup={data.actionZones?.setups?.breakout_retest_short} tone="short"/>
        </div>
      </section>

      <OiIntelligencePanel oi={data.oi}/>
      <GammaTable gamma={gamma}/>
      <LevelRail levels={levels}/>
      <div id="technical"><TechnicalPanelFull technical={data.technical}/></div>

      <section className="panel" id="plan">
        <div className="panel-head">
          <div><span className="eyebrow">EXECUTION ROADMAP</span><h2>Trade Plan — 4 ทาง</h2></div>
          <StatePill value={trade.status}/>
        </div>
        <div className="preferred-plan">
          <span className="eyebrow">แผนที่ให้ความสำคัญตอนนี้</span>
          <strong>{trade.preferredSetup ?? "WAIT"}</strong>
          <small>{trade.preferredAction ?? "รอให้เกิด Action ที่โซน"}</small>
        </div>
        <div className="plan-grid">
          <PlanCard title="BUY 1 — เบรกแนวต้าน" tone="long" setup={trade.buyBreakout}/>
          <PlanCard title="BUY 2 — เด้งจากแนวรับ" tone="long" setup={trade.buySupport}/>
          <PlanCard title="SELL 1 — ต้านไม่ผ่าน" tone="short" setup={trade.sellRejection}/>
          <PlanCard title="SELL 2 — หลุดแนวรับ" tone="short" setup={trade.sellBreakdown}/>
        </div>
        <div className="no-trade">State ยังไม่ผ่าน หรือ Risk gate ไม่ผ่าน → <b>NO TRADE</b></div>
      </section>

      <section className="two-col" id="reasoning">
        <section className="panel">
          <div className="panel-head"><div><span className="eyebrow">FLOW / TECHNICAL</span><h2>Market Read</h2></div></div>
          <p className="read-text">{regime.overview || regime.what || "ยังไม่มี market narrative ที่ยืนยันได้"}</p>
          <div className="metric-list">
            <div><span>HTF</span><strong>{String(data.technical?.htf ?? "—").toUpperCase()}</strong></div>
            <div><span>M15</span><strong>{data.technical?.m15?.trend ?? "—"}</strong></div>
            <div><span>M5</span><strong>{data.technical?.m5?.trend ?? "—"}</strong></div>
            <div><span>Location</span><strong>{levels.location ?? "—"}</strong></div>
          </div>
        </section>
        <section className="panel">
          <div className="panel-head"><div><span className="eyebrow">MACRO / CONTEXT</span><h2>Why</h2></div></div>
          <p className="read-text">{regime.why || "ยังไม่มีเหตุผลจาก evidence pack เพิ่มเติม"}</p>
          <div className="context-line">{regime.macro || "ไม่มี Macro/News evidence ที่เพียงพอ"}</div>
          <div className="context-line">{regime.financialEngineering || "ไม่มี Financial Engineering context เพิ่มเติม"}</div>
        </section>
      </section>

      <section className="two-col">
        <AuctionPanel auction={data.auction}/>
        <MacroPanel macro={data.macro}/>
      </section>
      <HistoricalEvidencePanel memory={data.historicalMemory} comparison={data.oi?.historyComparison}/>
      <NewsEvidencePanel news={data.news} intelligence={data.newsIntelligence}/>
      <MediaEvidencePanel media={data.media}/>
      <MultiDomainPanel data={data}/>
      <MarketFlowPanel data={data}/>
      <MarketStatePanel data={data}/>
      <EvidenceRegistryPanel data={data}/>
      <section className="two-col">
        <section className="panel">
          <div className="panel-head"><div><span className="eyebrow">ORDER FLOW</span><h2>Flow State</h2></div><span className="source-tag">{data.flow?.status ?? "—"}</span></div>
          <div className="metric-list">
            <div><span>Buy Aggression</span><strong>{compact(data.flow?.aggression?.buy)}</strong></div>
            <div><span>Sell Aggression</span><strong>{compact(data.flow?.aggression?.sell)}</strong></div>
            <div><span>Delta</span><strong>{compact(data.flow?.aggression?.delta)}</strong></div>
            <div><span>Book Imbalance</span><strong>{data.flow?.book?.imbalance != null ? Number(data.flow.book.imbalance).toFixed(2) : "—"}</strong></div>
          </div>
          <div className="context-line">{data.flow?.availability === "NOT_PROVIDED" ? "ยังไม่มี tick/order-book source จึงไม่สรุป aggressor flow" : "Flow ใช้เป็น evidence ไม่ใช่ direction oracle"}</div>
        </section>
        <DataClockPanel clock={data.dataClock}/>
      </section>

      <footer><span>Evidence &gt; Story</span><span>Updated {updated} ICT</span><span>Analysis only • No order execution</span></footer>
    </main>
  );
}

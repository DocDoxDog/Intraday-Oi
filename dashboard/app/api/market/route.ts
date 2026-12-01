import { NextResponse } from "next/server";
import { createClient } from "@supabase/supabase-js";
import { buildCme } from "./cme";

export const dynamic = "force-dynamic";
export const revalidate = 0;

function num(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function parseJson(value: unknown): Record<string, any> {
  if (value && typeof value === "object") return value as Record<string, any>;
  if (typeof value === "string") {
    try {
      const parsed = JSON.parse(value);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }
  return {};
}

function clean(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(clean);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, clean(v)])
    );
  }
  return value;
}

function routeFromLegacy(
  tradePlan: Record<string, any>,
  prefix: string,
  title: string,
  route: string,
  side: string,
  strategy: string,
  action: string,
): Record<string, any> {
  const trigger = num(tradePlan[prefix + "_trigger"]);
  const stop = num(tradePlan[prefix + "_stop"]);
  const targets = [1, 2, 3, 4, 5]
    .map((i) => num(tradePlan[prefix + "_tp" + i]))
    .filter((v): v is number => v !== null);
  return {
    route,
    title,
    side,
    strategy,
    state: tradePlan[prefix + "_state"] ?? (trigger !== null && stop !== null ? "ARMED" : "DATA_INSUFFICIENT"),
    trigger,
    entry_reference: trigger,
    stop,
    targets,
    action,
    risk: {},
    execution_authority: "NONE",
    legacy_fallback: true,
  };
}

function unavailableRoute(
  title: string,
  route: string,
  side: string,
  strategy: string,
  action: string,
): Record<string, any> {
  return {
    route,
    title,
    side,
    strategy,
    state: "DATA_INSUFFICIENT",
    trigger: null,
    entry_reference: null,
    stop: null,
    targets: [],
    action,
    risk: { status: "NO_TRADE", reason: "WAIT_FOR_NEW_DETERMINISTIC_SNAPSHOT" },
    execution_authority: "NONE",
    legacy_fallback: true,
  };
}

async function load() {
  const url = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY;

  if (!url || !key) {
    return NextResponse.json(
      { status: "ERROR", error: "SUPABASE_SERVER_ENV_MISSING" },
      { status: 500 }
    );
  }

  const supabase = createClient(url, key, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const query = await supabase
    .from("options_flow_snapshots")
    .select([
      "id",
      "captured_at",
      "contract",
      "dte",
      "future_price",
      "spot_price",
      "basis_diff",
      "cfd_price",
      "raw_series",
      "technical_context",
      "ai_summary",
      "gamma_table_url",
      "gamma_table_full_url",
    ].join(","))
    .order("captured_at", { ascending: false })
    .limit(1);

  const rows = query.data as Array<Record<string, any>> | null;
  const error = query.error as { message: string } | null;

  if (error) {
    return NextResponse.json({ status: "ERROR", error: error.message }, { status: 500 });
  }

  const row = rows?.[0];
  if (!row) {
    return NextResponse.json({ status: "NO_DATA" }, { status: 200 });
  }

  // Historical price canvas: read-only OHLCV from the canonical market_bars store.
  // Keep this separate from the options snapshot so the UI can show price context
  // without asking the browser to query Supabase directly.
  const barsQuery = await supabase
    .from("market_bars")
    .select("bar_time,open,high,low,close,volume,spread,session,is_final")
    .eq("instrument", "XAU/USD")
    .eq("timeframe", "m5")
    .order("bar_time", { ascending: false })
    .limit(144);

  const marketBars = (barsQuery.data ?? [])
    .slice()
    .reverse()
    .map((b: Record<string, any>) => ({
      time: b.bar_time,
      open: num(b.open),
      high: num(b.high),
      low: num(b.low),
      close: num(b.close),
      volume: num(b.volume),
      spread: num(b.spread),
      session: b.session ?? null,
      is_final: b.is_final ?? null,
    }))
    .filter((b: any) => b.open !== null && b.high !== null && b.low !== null && b.close !== null);

  const raw = parseJson(row.raw_series);
  const ai = parseJson(row.ai_summary);
  const technical = parseJson(row.technical_context);
  const marketMap = parseJson(ai.market_map);
  const tradePlan = parseJson(ai.trade_plan);
  const rawExecution = parseJson(tradePlan.execution_plan);

  // Older DB snapshots may predate the four-route engine. Normalize them at
  // the API boundary so the customer UI never loses a route silently.
  const execution = { ...rawExecution };
  if (!execution.long_reclaim) {
    execution.long_reclaim = execution.long ?? routeFromLegacy(
      tradePlan, "long", "BUY — เบรกต้าน", "BUY_BREAKOUT", "LONG",
      "BREAKOUT_RETEST", "เบรกและยืนเหนือโซน → รีเทสต์ไม่หลุด → BUY"
    );
  }
  if (!execution.long_support) {
    execution.long_support = unavailableRoute(
      "BUY — รับด้านล่าง", "BUY_SUPPORT", "LONG_SUPPORT",
      "REVERSAL", "แตะโซนรับ → reaction → M5 BOS ขึ้น → BUY"
    );
  }
  if (!execution.short_rejection) {
    execution.short_rejection = execution.short ?? routeFromLegacy(
      tradePlan, "short", "SELL — ต้านไม่ผ่าน", "SELL_REJECTION", "SHORT",
      "REVERSAL / FAILED_RETEST", "เด้งกลับต้าน → rejection → M5 BOS ลง → SELL"
    );
  }
  if (!execution.short_breakdown) {
    execution.short_breakdown = unavailableRoute(
      "SELL — หลุดแนวรับ", "SELL_BREAKDOWN", "SHORT",
      "BREAKOUT_RETEST", "หลุดแนวรับ → รีเทสต์ไม่ผ่าน → SELL"
    );
  }

  if (!execution.preferred_setup) {
    const bias = String(ai.bias ?? tradePlan.direction ?? "WAIT").toUpperCase();
    execution.preferred_setup =
      bias === "SELL" ? execution.short_rejection?.route :
      bias === "BUY" ? execution.long_reclaim?.route : null;
    execution.preferred_action =
      bias === "SELL" ? execution.short_rejection?.action :
      bias === "BUY" ? execution.long_reclaim?.action :
      "รอให้เกิด Action ที่โซน";
  }

  const localMaxDistance = Math.max(
    5,
    Number.isFinite(Number(process.env.LOCAL_TRADE_MAX_DISTANCE))
      ? Number(process.env.LOCAL_TRADE_MAX_DISTANCE)
      : 15,
  );
  const gateLocalRoute = (route: Record<string, any> | null): Record<string, any> | null => {
    if (!route) return route;
    const trigger = num(route.trigger ?? route.entry_reference);
    const current = num(row.cfd_price);
    if (trigger === null || current === null || Math.abs(trigger - current) <= localMaxDistance) return route;
    return {
      ...route,
      state: "WAIT",
      trigger: null,
      entry_reference: null,
      stop: null,
      targets: [],
      risk_blocked: true,
      risk: { status: "NO_TRADE", reason: "LEVEL_TOO_FAR" },
      watch_level: trigger,
      distance_from_current: Math.abs(trigger - current),
    };
  };
  for (const key of ["long_reclaim", "long_support", "short_rejection", "short_breakdown"]) {
    execution[key] = gateLocalRoute(execution[key] ?? null);
  }
  const activeRoutes = [
    execution.short_rejection, execution.short_breakdown,
    execution.long_reclaim, execution.long_support,
  ].filter((route: any) =>
    route && !["WAIT", "NO_TRADE", "INVALIDATED", "DATA_INSUFFICIENT"].includes(String(route.state ?? "").toUpperCase())
  );
  if (!activeRoutes.length) {
    execution.preferred_setup = null;
    execution.preferred_action = "รอให้เกิด Action ที่โซนใกล้ราคา";
  }

  const gamma = parseJson(raw.multi_expiry_gamma);
  const gammaZones = parseJson(raw.multi_expiry_gamma_zones);
  const primaryRows = Array.isArray(raw.strike_rows) ? raw.strike_rows : [];

  const matrix = Array.isArray(gamma.matrix)
    ? gamma.matrix.map((r: Record<string, unknown>) => {
        const out: Record<string, unknown> = { strike: num(r.strike) };
        for (const col of Array.isArray(gamma.columns) ? gamma.columns : []) {
          const code = String(col?.code ?? "");
          if (code) out[code] = num(r[code]);
        }
        return out;
      })
    : [];

  const primaryGamma = primaryRows
    .filter((r: Record<string, unknown>) => num(r.strike) !== null)
    .map((r: Record<string, unknown>) => ({
      strike: num(r.strike),
      call_oi: num(r.call_open_interest ?? r.call_oi),
      put_oi: num(r.put_open_interest ?? r.put_oi),
      call_gex: num(r.call_gex),
      put_gex: num(r.put_gex),
      net_gex: num(r.net_gex),
      call_iv: num(r.call_iv),
      put_iv: num(r.put_iv),
    }))
    .sort((a: any, b: any) => (b.strike ?? 0) - (a.strike ?? 0));

  const confirmation = parseJson(technical.confirmation);

  return NextResponse.json(clean({
    status: "OK",
    observedAt: row.captured_at,
    snapshotId: row.id,
    market: {
      contract: row.contract,
      dte: num(row.dte),
      futures: num(row.future_price),
      spot: num(row.spot_price),
      basis: num(row.basis_diff),
      cfd: num(row.cfd_price),
    },
    marketBars,
    marketBarsAsOf: marketBars.length ? marketBars[marketBars.length - 1].time : null,
    regime: {
      bias: ai.bias ?? tradePlan.direction ?? "WAIT",
      status: ai.analysis_status ?? tradePlan.status ?? "UNKNOWN",
      marketRegime: ai.market_regime ?? tradePlan.market_condition ?? "UNKNOWN",
      overview: ai.market_overview ?? "",
      what: ai.what ?? "",
      why: ai.why ?? "",
      financialEngineering: ai.financial_engineering ?? "",
      macro: ai.macro ?? "",
      microstructure: ai.market_microstructure ?? "",
    },
    technical: {
      htf: confirmation.bias ?? confirmation.htf_aligned ?? "UNKNOWN",
      m15: technical.m15 ?? {},
      m5: technical.m5 ?? {},
      confirmation,
    },
    levels: {
      r1: num(marketMap.R1),
      r2: num(marketMap.R2),
      r3: num(marketMap.R3),
      r4: num(marketMap.R4),
      r5: num(marketMap.R5),
      s1: num(marketMap.S1),
      s2: num(marketMap.S2),
      s3: num(marketMap.S3),
      s4: num(marketMap.S4),
      s5: num(marketMap.S5),
      pivot: num(marketMap.pivot),
      callWall: num(marketMap.call_wall),
      putWall: num(marketMap.put_wall),
      longTrigger: num(marketMap.long_trigger),
      shortTrigger: num(marketMap.short_trigger),
      localTradeMaxDistance: num(marketMap.local_trade_max_distance),
      localActionResistance: num(marketMap.local_action_resistance),
      localActionSupport: num(marketMap.local_action_support),
      localDistanceMode: marketMap.local_distance_mode ?? "UNKNOWN",
      localAtr14: num(marketMap.local_atr14),
      localMaxAtr: num(marketMap.local_max_atr),
      longSupportTrigger: num(marketMap.long_support_trigger),
      longReclaimTrigger: num(marketMap.long_reclaim_trigger),
      shortRejectionTrigger: num(marketMap.short_rejection_trigger),
      shortBreakdownTrigger: num(marketMap.short_breakdown_trigger),
      longInvalidation: num(marketMap.long_invalidation),
      longSupportInvalidation: num(marketMap.long_support_invalidation),
      shortInvalidation: num(marketMap.short_invalidation),
      location: marketMap.location_state ?? "UNKNOWN",
    },
    trade: {
      status: execution.state ?? tradePlan.status ?? "UNKNOWN",
      direction: tradePlan.direction ?? "WAIT",
      preferredSetup: execution.preferred_setup ?? null,
      preferredAction: execution.preferred_action ?? "รอให้เกิด Action ที่โซน",
      long: execution.long ?? null,
      longSupport: execution.long_support ?? null,
      short: execution.short ?? null,
      buyBreakout: execution.long_reclaim ?? null,
      buySupport: execution.long_support ?? null,
      sellRejection: execution.short_rejection ?? null,
      sellBreakdown: execution.short_breakdown ?? null,
      routes: Array.isArray(execution.routes) ? execution.routes : [
        execution.long_reclaim ?? null,
        execution.long_support ?? null,
        execution.short_rejection ?? null,
        execution.short_breakdown ?? null,
      ].filter(Boolean),
    },
    actionZones: ai.action_zones ?? ai.actionZones ?? { status: "DATA_INSUFFICIENT", setups: {} },
    auction: ai.auction ?? { status: "UNKNOWN" },
    macro: ai.macro_state ?? ai.macro ?? { status: "UNKNOWN" },
    flow: ai.order_flow ?? { status: "UNKNOWN", hypotheses: [] },
    dataClock: ai.data_clock ?? { status: "UNKNOWN" },
    gamma: {
      status: gamma.status ?? "UNKNOWN",
      currentPrice: num(gamma.current_price),
      columns: Array.isArray(gamma.columns) ? gamma.columns : [],
      displayColumns: Array.isArray(gamma.display_columns) ? gamma.display_columns : [],
      matrix,
      primary: primaryGamma,
      zones: gammaZones,
    },
    oi: {
      totals: raw.totals ?? {},
      gex: raw.gex ?? {},
      deltaExposure: raw.delta_exposure ?? {},
      flowHypotheses: raw.flow_hypotheses ?? {},
      migration: raw.oi_migration ?? {},
      historyDelta1h: raw.history_delta_1h ?? {},
      historyComparison: raw.history_comparison ?? {},
      positioningRows: Array.isArray(raw.oi_positioning_rows) ? raw.oi_positioning_rows.slice(0, 80) : [],
    },
    news: Array.isArray(raw.news_context) ? raw.news_context.slice(0, 30) : [],
    newsIntelligence: raw.news_intelligence ?? {},
    historicalMemory: raw.historical_memory ?? {},
    macroRaw: raw.macro_state ?? {},
    multiDomain: raw.multi_domain ?? {},
    marketFlow: raw.market_flow ?? {},
    marketState: raw.market_state ?? {},
    structuralPath: ai.structural_path ?? raw.market_flow?.path ?? {},
    priceMemory: ai.price_memory ?? raw.market_flow?.price_memory ?? {},
    structuralNodes: Array.isArray(ai.structural_nodes) ? ai.structural_nodes : (raw.market_flow?.nodes ?? []),
    rawSeries: raw,
    cme: buildCme(raw, row),
    media: {
      gammaTableUrl: row.gamma_table_url ?? null,
      gammaTableFullUrl: row.gamma_table_full_url ?? null,
    },
  }));
}


const TTL_MS = Math.max(0, Number(process.env.MARKET_CACHE_TTL_SECONDS ?? "30")) * 1000;
let cache: { at: number; body: unknown } | null = null;

export async function GET() {
  const now = Date.now();
  if (cache && TTL_MS > 0 && now - cache.at < TTL_MS) {
    return NextResponse.json(cache.body, { headers: { "Cache-Control": "public, s-maxage=30, stale-while-revalidate=60", "X-Cache": "HIT" } });
  }
  const res = await load();
  let body: any = null;
  try { body = await res.clone().json(); } catch {}
  if (res.status === 200 && body?.status === "OK") {
    cache = { at: now, body };
    res.headers.set("Cache-Control", "public, s-maxage=30, stale-while-revalidate=60");
    res.headers.set("X-Cache", "MISS");
    return res;
  }
  if (cache && (res.status >= 500 || body?.status === "ERROR")) {
    return NextResponse.json({ ...(cache.body as object), stale: true, staleSince: new Date(cache.at).toISOString() }, { headers: { "X-Cache": "STALE" } });
  }
  return res;
}

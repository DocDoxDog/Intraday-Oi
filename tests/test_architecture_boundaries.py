"""Renderers must not recompute signals. KNOWN may only shrink."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = {"gex", "dex", "svi_arbitrage", "cfd_anchor", "live_price_refresh", "twelve_data", "cme_market",
            "basis_memory", "technical_analysis", "smc_structure_engine", "elliott_counter", "market_psychology"}
RENDERERS = ("tv_chart", "market_story_chart", "gamma_chart", "plan_overlay", "smc_chart_v3",
             "volatility_profile_chart", "oi_chart", "liquidity_map", "telegram", "telegram_delivery",
             "discord", "line", "customer_narrative_writer", "desk_voice")
KNOWN = {("market_story_chart", "cfd_anchor"), ("volatility_profile_chart", "cfd_anchor")}


def _imports(name):
    found = set()
    for node in ast.walk(ast.parse((ROOT / "src" / f"{name}.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            found.add((node.module or "").split(".")[-1])
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name.split(".")[-1] for alias in node.names)
    return found


def test_no_new_upstream_imports_in_renderers():
    violations = {(r, m) for r in RENDERERS for m in _imports(r) & UPSTREAM}
    assert violations == KNOWN

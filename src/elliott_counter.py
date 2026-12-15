"""Elliott Wave candidate counter (pure functions over alternating pivots).

Elliott counting is not only the 5-wave impulse.  This module enumerates the
common structures that end at the latest pivot, scores each by rule
satisfaction plus Fibonacci/alternation guidelines, and returns the best count
with honest alternates.  Everything is a *candidate*, never a forecast.

Structures
  motive       impulse (0-1-2-3-4-5, extension / truncation), in-progress W5 / W3->W4,
               ending diagonal (overlap allowed, converging legs)
  corrective   zigzag (A-B-C), flat (regular / expanded / running),
               triangle (contracting / expanding, A-B-C-D-E),
               double three (W-X-Y, W and Y each a zigzag or flat)

Input pivots: ``[{"index": int, "price": float, "type": "H"|"L"}, ...]`` that
alternate H/L, oldest first (the last one may carry ``provisional``).
"""
from __future__ import annotations

from typing import Any

BULL, BEAR, NEUTRAL = "BULLISH", "BEARISH", "NEUTRAL"


def _fmt(v: float) -> str:
    return f"{v:,.1f}"


def _legs(p: list[dict[str, Any]], s: int) -> list[float]:
    """Signed leg sizes, positive when the leg runs with direction ``s``."""
    out = []
    for i in range(len(p) - 1):
        raw = p[i + 1]["price"] - p[i]["price"]
        out.append(raw * (1 if i % 2 == 0 else -1) * s)
    return out


def _retr(num: float, den: float) -> float:
    return abs(num) / abs(den) if den else 0.0


def _near(value: float, target: float, tol: float = 0.18) -> bool:
    return target > 0 and abs(value - target) <= tol * target


def _cand(name, family, p, labels, score, *, status, headline, detail, invalid, target=None,
          lines=None, side=None, max_score=7.0):
    conf = score / max_score
    return {
        "pattern": name, "family": family, "pivots": p, "labels": labels,
        "score": round(score, 2), "status": status, "headline": headline, "detail": detail,
        "invalidation": invalid, "target": target, "lines": lines or [], "side": side or status,
        "confidence": "HIGH" if conf >= 0.75 else "MED" if conf >= 0.5 else "LOW",
    }


# ------------------------------------------------------------------ motive
def _impulse(p, s, n):
    """n = 4 (0-3), 5 (0-4) or 6 (0-5) pivots."""
    pr = [x["price"] for x in p]
    up = s > 0
    d = lambda a, b: (pr[b] - pr[a]) * s            # noqa: E731 - signed move a->b
    w1, w2, w3 = d(0, 1), d(1, 2), d(2, 3)
    if w1 <= 0 or w3 <= 0 or d(0, 2) <= 0 or d(1, 3) <= 0:
        return None                                   # W2 inside W1 / W3 beyond W1
    score, notes = 3.0, []
    r2 = _retr(w2, w1)
    if 0.382 <= r2 <= 0.786:
        score += 1
    if w3 >= 1.382 * w1:
        score += 1
        notes.append("W3 extended")
    if n >= 5:
        if d(1, 4) <= 0:
            return None                               # W4 overlaps W1 -> not an impulse
        w4 = -d(3, 4)
        if w4 <= 0:
            return None
        if 0.236 <= _retr(w4, w3) <= 0.5:
            score += 1
        if _near(r2, 0.5, 0.6) != _near(_retr(w4, w3), 0.5, 0.6):
            score += 0.5                              # alternation: one deep, one shallow
    if n == 6:
        w5 = d(4, 5)
        if w5 <= 0 or w3 < min(w1, w5):
            return None                               # W3 never the shortest
        trunc = d(3, 5) <= 0
        if trunc:
            score -= 1
            notes.append("truncated 5th")
        elif _near(w5, w1, 0.25) or _near(w5, 0.618 * w1, 0.25):
            score += 1
        if w5 > 1.382 * w3 and w5 > w1 * 1.2:
            notes.append("W5 extended")
        head = "W5 done → ABC?" + (" (truncated)" if trunc else "")
        return _cand("impulse", "motive", p, ["0", "1", "2", "3", "4", "5"], score,
                     status=NEUTRAL, headline=head,
                     detail="five-wave impulse candidate complete; an A-B-C correction usually follows"
                            + (f" ({', '.join(notes)})" if notes else ""),
                     invalid=pr[5], side=BEAR if up else BULL,
                     target=pr[5] - s * 0.382 * abs(pr[5] - pr[0]))
    if n == 5:
        tgt = pr[4] + s * w1
        return _cand("impulse", "motive", p, ["0", "1", "2", "3", "4"], score,
                     status=BULL if up else BEAR, headline=f"in W5 → {_fmt(tgt)}",
                     detail="W4 did not overlap W1; W5 often ≈ W1 (or 0.618×W1 when W3 is extended)"
                            + (f" ({', '.join(notes)})" if notes else ""),
                     invalid=pr[1], target=tgt)
    tgt = pr[3] - s * 0.382 * w3
    return _cand("impulse", "motive", p, ["0", "1", "2", "3"], score - 0.5,
                 status=NEUTRAL, headline=f"W3 done? · W4 ~{_fmt(tgt)}",
                 detail="W3 beyond W1; a shallow W4 (~38% of W3) is typical, W4 must stay clear of W1"
                        + (f" ({', '.join(notes)})" if notes else ""),
                 invalid=pr[1], target=tgt, side=BULL if up else BEAR)


def _diagonal(p, s):
    """Ending (contracting) diagonal: overlap of W4 with W1 allowed."""
    if len(p) != 6:
        return None
    pr = [x["price"] for x in p]
    d = lambda a, b: (pr[b] - pr[a]) * s            # noqa: E731
    w1, w2, w3, w4, w5 = d(0, 1), -d(1, 2), d(2, 3), -d(3, 4), d(4, 5)
    if min(w1, w2, w3, w4, w5) <= 0:
        return None
    if d(0, 2) <= 0 or d(1, 3) <= 0 or d(2, 4) <= 0 or d(3, 5) <= 0:
        return None                                   # each wave beyond the previous same-side pivot
    if d(1, 4) > 0:
        return None                                   # no overlap -> plain impulse
    if not (w1 > w3 > w5 and w2 > w4):
        return None                                   # contracting wedge
    score = 4.0 + (1 if w3 / w1 < 0.9 else 0) + (1 if w5 / w3 < 0.9 else 0)
    # wedge boundaries: 1-3-5 and 2-4
    lines = [((p[1]["index"], pr[1]), (p[5]["index"], pr[5])),
             ((p[2]["index"], pr[2]), (p[4]["index"], pr[4]))]
    return _cand("ending diagonal", "motive", p, ["0", "1", "2", "3", "4", "5"], score,
                 status=NEUTRAL, headline="Ending diagonal · W5 done?",
                 detail="converging 5-3-3-3-3 wedge, W4 overlaps W1; usually a sharp reversal back to the wedge origin",
                 invalid=pr[5], side=BEAR if s > 0 else BULL, target=pr[2], lines=lines)


# -------------------------------------------------------------- corrective
def _abc(p, s):
    """4 pivots 0,A,B,C -> zigzag or flat (s = direction of A)."""
    pr = [x["price"] for x in p]
    a = (pr[1] - pr[0]) * s
    if a <= 0:
        return None
    b = -(pr[2] - pr[1]) * s
    c = (pr[3] - pr[2]) * s
    if b <= 0 or c <= 0:
        return None
    rb = _retr(b, a)
    exp_side = BEAR if s > 0 else BULL                 # correction against a move usually ends the counter-move
    lab = ["0", "A", "B", "C"]
    c_vs_a = c / a
    beyond_a = (pr[3] - pr[1]) * s > 0
    out = []
    if rb < 0.9:
        if not beyond_a or c_vs_a < 0.618:
            return None
        score = 3.5 + (1 if 0.382 <= rb <= 0.786 else 0) + (1 if _near(c_vs_a, 1.0, 0.2) or _near(c_vs_a, 1.618, 0.15) else 0)
        out.append(_cand("zigzag", "corrective", p, lab, score, status=NEUTRAL,
                         headline="ABC zigzag · C done?",
                         detail=f"5-3-5 zigzag: B retraced {rb:.0%} of A, C = {c_vs_a:.2f}×A; "
                                f"after C the prior trend tends to resume",
                         invalid=pr[3], side=exp_side, target=pr[3] - s * 0.618 * abs(pr[3] - pr[0])))
    else:
        if rb <= 1.05:
            name = "regular flat"
        elif rb <= 1.38:
            name = "expanded flat"
        else:
            name = None
        if name and (pr[3] - pr[1]) * s >= -0.1 * a:
            score = 3.5 + (1 if c_vs_a >= 1.0 else 0.5) + (1 if name == "regular flat" else 0.5)
            out.append(_cand(name, "corrective", p, lab, score, status=NEUTRAL,
                             headline=f"{name.title()} · C done?",
                             detail=f"3-3-5 {name}: B retraced {rb:.0%} of A, C = {c_vs_a:.2f}×A; "
                                    f"sideways correction, trend usually resumes",
                             invalid=pr[3], side=exp_side, target=pr[3] - s * 0.618 * abs(pr[3] - pr[0])))
        elif rb > 1.0 and not beyond_a:
            out.append(_cand("running flat", "corrective", p, lab, 3.6 + (1 if rb < 1.38 else 0),
                             status=NEUTRAL, headline="Running flat · C done?",
                             detail=f"B beyond A's start ({rb:.0%}) but C fails to reach A's end: strong underlying trend",
                             invalid=pr[3], side=exp_side))
    return out[0] if out else None


def _triangle(p, s):
    if len(p) != 6:
        return None
    pr = [x["price"] for x in p]
    legs = [abs(pr[i + 1] - pr[i]) for i in range(5)]  # A,B,C,D,E
    a_, b_, c_, d_, e_ = legs
    # pivot k: highs/lows of the two boundaries (skip pivot 0, the start of A)
    up = s > 0
    first_side = [pr[1], pr[3], pr[5]] if up else [pr[2], pr[4]]        # A-side boundary points
    seq_a = [pr[1], pr[3], pr[5]] if up else [pr[1], pr[3], pr[5]]
    seq_b = [pr[2], pr[4]]
    contracting = c_ < a_ and e_ < c_ and d_ < b_ and (
        (seq_a[0] > seq_a[1] > seq_a[2] and seq_b[0] < seq_b[1]) if up else
        (seq_a[0] < seq_a[1] < seq_a[2] and seq_b[0] > seq_b[1]))
    expanding = c_ > a_ and e_ > c_ and d_ > b_
    if not (contracting or expanding):
        return None
    name = "contracting triangle" if contracting else "expanding triangle"
    score = 4.5 + (1 if all(0.5 <= legs[i + 1] / legs[i] <= 0.95 for i in range(0, 3)) and contracting else 0)
    lines = [((p[1]["index"], pr[1]), (p[5]["index"], pr[5])),
             ((p[2]["index"], pr[2]), (p[4]["index"], pr[4]))]
    thrust_dir = -s
    tgt = pr[5] + thrust_dir * a_
    return _cand(name, "corrective", p, ["0", "A", "B", "C", "D", "E"], score,
                 status=BULL if thrust_dir > 0 else BEAR,
                 headline=f"{name.split()[0].title()} triangle · E done? → thrust {_fmt(tgt)}",
                 detail="3-3-3-3-3 triangle (usually wave 4 / B / X); breakout thrust ≈ widest leg (A) "
                        "projected from the E point",
                 invalid=pr[4], target=tgt, lines=lines, max_score=6.0)


def _double_three(p, s):
    """8 pivots: W = (0,A,B,C), X, Y = (a,b,c) with W and Y same direction."""
    if len(p) != 8:
        return None
    pr = [x["price"] for x in p]
    w = _abc(p[:4], s)
    if not w:
        return None
    w_size = (pr[3] - pr[0]) * s
    x_ret = -(pr[4] - pr[3]) * s / w_size if w_size else 0
    if not 0.3 <= x_ret <= 1.0:
        return None
    y_leg = (pr[7] - pr[4]) * s
    if y_leg <= 0 or (pr[5] - pr[4]) * s <= 0 or (pr[7] - pr[5]) * s <= 0:
        return None
    # Y third leg beyond its first leg's end (zigzag-like) and Y comparable to W
    if (pr[7] - pr[5]) * s <= 0:
        return None
    ratio = y_leg / w_size
    if not 0.6 <= ratio <= 1.9:
        return None
    score = 3.8 + (1 if 0.4 <= x_ret <= 0.8 else 0.4) + (1 if _near(ratio, 1.0, 0.25) or _near(ratio, 1.618, 0.2) else 0)
    exp_side = BEAR if s > 0 else BULL
    return _cand("double three", "corrective", p, ["0", "W-a", "W-b", "W", "X", "Y-a", "Y-b", "Y"],
                 score, status=NEUTRAL, headline="Double three W-X-Y · Y done?",
                 detail=f"two corrective groups joined by X (X retraced {x_ret:.0%} of W, Y = {ratio:.2f}×W); "
                        f"complex sideways correction, trend resumes after Y",
                 invalid=pr[7], side=exp_side, max_score=6.0)


# -------------------------------------------------------------------- main
def enumerate_counts(pivot_sets: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """All candidates ending at the latest pivot of each supplied pivot list."""
    cands: list[dict[str, Any]] = []
    for pivots in pivot_sets:
        for n in (4, 5, 6):
            if len(pivots) >= n:
                seq = pivots[-n:]
                for s in ((1 if seq[0]["type"] == "L" else -1),):
                    c = _impulse(seq, s, n)
                    if c:
                        cands.append(c)
        if len(pivots) >= 6:
            seq = pivots[-6:]
            s = 1 if seq[0]["type"] == "L" else -1
            for fn in (_diagonal, _triangle):
                c = fn(seq, s)
                if c:
                    cands.append(c)
        if len(pivots) >= 4:
            seq = pivots[-4:]
            s = 1 if seq[0]["type"] == "L" else -1
            c = _abc(seq, s)
            if c:
                cands.append(c)
        if len(pivots) >= 8:
            seq = pivots[-8:]
            s = 1 if seq[0]["type"] == "L" else -1
            c = _double_three(seq, s)
            if c:
                cands.append(c)
    # a complete structure beats the same structure's partial reading only through score
    cands.sort(key=lambda c: (-c["score"], -len(c["pivots"])))
    seen, uniq = set(), []
    for c in cands:
        key = (c["pattern"], c["pivots"][0]["index"], c["pivots"][-1]["index"])
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    return uniq


def best_count(pivot_sets: list[list[dict[str, Any]]]) -> dict[str, Any] | None:
    cands = enumerate_counts(pivot_sets)
    if not cands:
        return None
    best = dict(cands[0])
    best["alternates"] = [
        {"pattern": c["pattern"], "headline": c["headline"], "confidence": c["confidence"]}
        for c in cands[1:] if c["pattern"] != best["pattern"]
    ][:2]
    return best

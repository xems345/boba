"""Stage 5: work out a tip's outcome from a confirmed final score.
Rules (shown to the user in the README):
- Football and hockey markets settle on regular time. If the final score includes extra time,
  overtime or a shootout, the outcome is unknown (the regular-time score is not in the free data).
- Basketball and American football include overtime, as bookmakers usually do.
- Quarter lines (2.25, -0.75 ...) split the stake in two halves: half win / half loss.
- Half markets, corners, cards, team totals and European handicaps are not settled automatically: unknown.
- Cancelled or postponed events: void.
"""
REGULAR_TIME = {"football", "hockey", None}
AUTO_SPORTS = {"football", "hockey", "basketball", "american_football", "baseball", None}

def _lines(line):
    if round(line * 4) % 2:
        return [line - 0.25, line + 0.25]
    return [line]

def _one(x):
    return "win" if x > 1e-9 else "loss" if x < -1e-9 else "push"

def _merge(parts):
    s = set(parts)
    if len(s) == 1:
        return parts[0]
    if s == {"win", "push"}:
        return "half_win"
    if s == {"loss", "push"}:
        return "half_loss"
    return "unknown"

def settle_market(market, hs, aw):
    """Returns (outcome, note). hs/aw are home/away scores as the tip names the teams."""
    if not market:
        return "unknown", "market not recognised"
    t, side, line = market.get("type"), market.get("side"), market.get("line")
    if market.get("period"):
        return "unknown", f"period/special market ({market['period']}) is not settled automatically"
    if t == "1x2":
        res = "home" if hs > aw else "away" if aw > hs else "draw"
        return ("win" if res == side else "loss"), ""
    if t == "dc":
        side = side.upper() if isinstance(side, str) else side
        ok = {"1X": hs >= aw, "X2": aw >= hs, "2X": aw >= hs, "12": hs != aw}.get(side)
        return ("unknown", "bad double chance") if ok is None else ("win" if ok else "loss", "")
    if t == "dnb":
        if side not in ("home", "away"):
            return "unknown", "bad draw-no-bet selection"
        if hs == aw:
            return "push", "draw: stake returned"
        return ("win" if (hs > aw) == (side == "home") else "loss"), ""
    if t == "total" and line is not None:
        tot = hs + aw
        return _merge([_one(tot - l if side == "over" else l - tot) for l in _lines(line)]), ""
    if t == "handicap" and line is not None:
        diff = hs - aw if side == "home" else aw - hs
        return _merge([_one(diff + l) for l in _lines(line)]), ""
    if t == "btts":
        both = hs > 0 and aw > 0
        return ("win" if both == (side == "yes") else "loss"), ""
    return "unknown", f"market type {t} is not settled automatically"

def settle_leg(leg, sport, result):
    """result: dict from sports.lookup with status Finished."""
    if result.get("void"):
        return "void", result.get("detail") or "event cancelled or postponed"
    if sport not in AUTO_SPORTS:
        return "unknown", f"automatic settlement not supported for {sport}"
    if result.get("extra_time") and sport in REGULAR_TIME:
        return "unknown", "final score includes extra time/overtime; regular-time score not available"
    hs, aw = result["home_score"], result["away_score"]
    if result.get("swapped"):
        hs, aw = aw, hs
    return settle_market(leg["market"], hs, aw)

def leg_return(outcome, odds):
    return {"win": odds, "half_win": (1 + odds) / 2 if odds else None, "push": 1.0, "void": 1.0,
            "half_loss": 0.5, "loss": 0.0}.get(outcome)

def settle_acca(outcomes, odds):
    """Accumulator = one tip. Any lost leg loses it. Void/push legs drop out (odds recalculated).
    With half results the payout decides: above stake = win, below = loss, equal = push."""
    if "loss" in outcomes:
        return "loss", "a leg lost"
    if "unknown" in outcomes:
        return "unknown", "a leg could not be confirmed"
    if "pending" in outcomes:
        return "pending", ""
    if all(o in ("void", "push") for o in outcomes):
        return "push", "all legs void/push"
    if all(o in ("win", "void", "push") for o in outcomes):
        return "win", ""
    if any(x is None for x in odds):
        return "unknown", "half result in a leg without odds"
    r = 1.0
    for o, x in zip(outcomes, odds):
        r *= leg_return(o, x)
    r = round(r, 6)
    return ("win" if r > 1 else "loss" if r < 1 else "push"), f"payout {r:.3f}x stake"

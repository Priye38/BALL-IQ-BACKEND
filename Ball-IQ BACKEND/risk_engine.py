# ─────────────────────────────────────────────────────────────
#  hoops-oracle / risk_engine.py
#  Pure Python risk scoring — mirrors the JS version in the dashboard
#  Takes AI analysis text + Polymarket odds + game data → risk object
# ─────────────────────────────────────────────────────────────

import re


CONF_META = {
    "HIGH": {"units": 3, "emoji": "🟢"},
    "MED":  {"units": 2, "emoji": "🟡"},
    "LOW":  {"units": 1, "emoji": "🟠"},
    "PASS": {"units": 0, "emoji": "⚪"},
}


def avg(lst):
    return round(sum(lst) / len(lst), 1) if lst else 0


def compute_risk(analysis_text, odds, game):
    """
    Returns a risk dict from agent analysis text + market odds + game data.
    Mirrors the computeRisk() function in the React dashboard exactly.
    """
    if not analysis_text or not odds:
        return None

    t = analysis_text.upper()

    # 1. Direction
    over_count  = len(re.findall(r'\bOVER\b',  t))
    under_count = len(re.findall(r'\bUNDER\b', t))
    pass_kw = ["TOO CLOSE", "NO CLEAR EDGE", "SKIP", "PASS", "AVOID", "COIN FLIP"]
    is_pass = any(k in t for k in pass_kw) or over_count == under_count
    pick = "PASS" if is_pass else ("OVER" if over_count > under_count else "UNDER")

    # 2. Projected total
    match = re.search(r'(\d{3}(?:\.\d)?)\s*(?:points?|pts|total)', analysis_text, re.IGNORECASE)
    proj  = float(match.group(1)) if match else None

    # 3. Edge
    edge     = round(proj - odds["line"], 1) if proj else None
    abs_edge = abs(edge) if edge is not None else 0

    # 4. Confidence
    hi_sigs = ["STRONGLY", "CLEAR EDGE", "HIGH CONFIDENCE", "SIGNIFICANTLY", "STRONG LEAN", "COMFORTABLY"]
    lo_sigs = ["SLIGHT", "MARGINAL", "NARROW", "THIN", "CLOSE", "CAUTIOUS", "UNCERTAIN"]
    hi = any(k in t for k in hi_sigs)
    lo = any(k in t for k in lo_sigs)

    home_inj = game.get("stats", {}).get("home", {}).get("injuries", [])
    away_inj = game.get("stats", {}).get("away", {}).get("injuries", [])
    all_inj  = home_inj + away_inj
    has_out  = any("out" in i.lower() for i in all_inj)

    vol_str  = odds.get("volume", "$999K").replace("$", "").replace("K", "")
    try:    low_vol = float(vol_str) < 60
    except: low_vol = False

    mv = odds.get("movement", "→ 0.0")
    mv_against = (pick == "OVER" and mv.startswith("↓")) or (pick == "UNDER" and mv.startswith("↑"))

    if is_pass:
        conf = "PASS"
    elif hi and abs_edge >= 4 and not has_out and not low_vol:
        conf = "HIGH"
    elif lo or abs_edge < 2 or mv_against:
        conf = "LOW"
    else:
        conf = "MED"

    # 5. Conditions
    conditions = []
    if not has_out and not all_inj:
        conditions.append({"ok": True,  "text": "No significant injuries reported"})
    if has_out:
        outs = [i for i in all_inj if "out" in i.lower()]
        conditions.append({"ok": False, "text": f"Key player out — {', '.join(outs)}"})
    for i in all_inj:
        if "questionable" in i.lower():
            conditions.append({"ok": None, "text": f"Monitor: {i}"})
    if not mv_against:
        conditions.append({"ok": True,  "text": "Line movement in your direction"})
    else:
        conditions.append({"ok": False, "text": "Line moving against pick — watch carefully"})
    if not low_vol:
        conditions.append({"ok": True,  "text": f"Healthy market volume ({odds.get('volume')})"})
    else:
        conditions.append({"ok": False, "text": f"Low volume ({odds.get('volume')}) — be cautious"})
    if abs_edge >= 4:
        conditions.append({"ok": True,  "text": f"Edge: {'+' if edge > 0 else ''}{edge} pts vs line"})
    elif edge is not None:
        conditions.append({"ok": None,  "text": f"Thin edge: {'+' if edge > 0 else ''}{edge} pts"})
    if is_pass:
        conditions.append({"ok": False, "text": "Agent recommends PASS on this game"})

    home_l5 = game.get("stats", {}).get("home", {}).get("last5", [])
    away_l5 = game.get("stats", {}).get("away", {}).get("last5", [])

    return {
        "pick":         pick,
        "proj":         proj,
        "edge":         edge,
        "conf":         conf,
        "units":        CONF_META[conf]["units"],
        "emoji":        CONF_META[conf]["emoji"],
        "conditions":   conditions,
        "combinedL5":   round(avg(home_l5) + avg(away_l5), 1),
        "paceGap":      round(
            game.get("stats", {}).get("home", {}).get("pace", 0) -
            game.get("stats", {}).get("away", {}).get("pace", 0), 1
        ),
    }

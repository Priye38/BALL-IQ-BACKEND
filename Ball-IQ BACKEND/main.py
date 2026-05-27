# ─────────────────────────────────────────────────────────────
#  hoops-oracle / main.py
#  Flask backend — entry point for Replit
#  Serves NBA data + Polymarket odds + AI analysis to the dashboard
#  Runs the Telegram bot in a background thread
# ─────────────────────────────────────────────────────────────

import os, json, time, threading, requests
from datetime import datetime
from flask import Flask, jsonify, request
from flask_cors import CORS
from dotenv import load_dotenv

# Local modules
import nba_fetcher, ai_engine, risk_engine, telegram_bot

load_dotenv()

app = Flask(__name__)
CORS(app)  # Allow frontend Repl to call this backend

# ── In-memory cache (resets on reboot, fine for game-night use) ──
CACHE = {
    "games":      [],
    "team_stats": {},
    "injuries":   {},
    "pm_odds":    {},
    "analyses":   {},
    "risks":      {},
    "last_fetch": None,
}
CACHE_TTL = 300  # seconds (5 mins)


# ── Polymarket fetch ──────────────────────────────────────────
GAMMA_API = "https://gamma-api.polymarket.com"

def fetch_polymarket(games):
    """
    Tries to pull live NBA O/U odds from Polymarket's Gamma API.
    Falls back to estimated lines if nothing matches.
    """
    pm = {}
    try:
        r = requests.get(
            f"{GAMMA_API}/markets",
            params={"active": "true", "limit": 100, "tag": "nba"},
            timeout=8,
        )
        r.raise_for_status()
        markets = r.json()
        if isinstance(markets, dict):
            markets = markets.get("markets", [])

        for m in markets:
            title = (m.get("question") or m.get("title") or "").lower()
            for g in games:
                home = g["home_team"]["abbreviation"].lower()
                away = g["visitor_team"]["abbreviation"].lower()
                if home in title or away in title:
                    k = f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}"
                    if k not in pm and m.get("outcomePrices"):
                        try:
                            prices = m["outcomePrices"]
                            if isinstance(prices, str):
                                prices = json.loads(prices)
                            pm[k] = {
                                "line":      float(m.get("bestBid", 220)),
                                "overOdds":  float(prices[0]),
                                "underOdds": float(prices[1]),
                                "volume":    f"${round(float(m.get('volume', 0))/1000)}K",
                                "movement":  "→ 0.0",
                            }
                        except:
                            pass
    except Exception as e:
        print(f"[main] Polymarket fetch error: {e}")

    # Fill missing games with estimated lines
    for g in games:
        k = f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}"
        if k not in pm:
            pm[k] = {
                "line":      220.5,
                "overOdds":  0.50,
                "underOdds": 0.50,
                "volume":    "—",
                "movement":  "→ 0.0",
            }
    return pm


# ── Cache refresh ─────────────────────────────────────────────
def refresh_cache():
    """Fetches all data and populates the in-memory cache."""
    print("[main] Refreshing cache…")
    try:
        games      = nba_fetcher.get_todays_games()
        team_stats = nba_fetcher.get_team_stats()
        injuries   = nba_fetcher.get_injuries()
        games      = nba_fetcher.enrich_games(games, team_stats, injuries)
        pm         = fetch_polymarket(games)

        CACHE["games"]      = games
        CACHE["team_stats"] = team_stats
        CACHE["injuries"]   = injuries
        CACHE["pm_odds"]    = pm
        CACHE["last_fetch"] = time.time()
        print(f"[main] Cache refreshed — {len(games)} games, {len(pm)} PM markets.")
    except Exception as e:
        print(f"[main] refresh_cache error: {e}")


def maybe_refresh():
    """Refresh cache if stale or empty."""
    age = time.time() - (CACHE["last_fetch"] or 0)
    if not CACHE["last_fetch"] or age > CACHE_TTL:
        refresh_cache()


# ── Routes ────────────────────────────────────────────────────

@app.route("/health")
def health():
    return jsonify({"status": "ok", "time": datetime.now().isoformat()})


@app.route("/api/games")
def get_games():
    """Returns today's enriched games + Polymarket odds."""
    maybe_refresh()
    return jsonify({
        "games":    CACHE["games"],
        "pm_odds":  CACHE["pm_odds"],
        "updated":  CACHE["last_fetch"],
        "count":    len(CACHE["games"]),
    })


@app.route("/api/analyse/<game_key>")
def analyse_game(game_key):
    """
    Runs AI analysis for a specific game (e.g. BOS-LAL).
    Returns analysis text + risk scorecard.
    """
    maybe_refresh()

    # Find the game
    game = next(
        (g for g in CACHE["games"]
         if f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}" == game_key),
        None
    )
    if not game:
        return jsonify({"error": f"Game {game_key} not found"}), 404

    # Return cached analysis if fresh
    if game_key in CACHE["analyses"]:
        return jsonify(CACHE["analyses"][game_key])

    odds = CACHE["pm_odds"].get(game_key, {
        "line": 220.5, "overOdds": 0.50, "underOdds": 0.50,
        "volume": "—", "movement": "→ 0.0"
    })

    try:
        memory = ai_engine.load_user_profile()
        text   = ai_engine.analyse_game(game, odds, memory)
        risk   = risk_engine.compute_risk(text, odds, game)

        result = {"game_key": game_key, "analysis": text, "risk": risk, "odds": odds}
        CACHE["analyses"][game_key] = result
        CACHE["risks"][game_key]    = risk
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/refine/<game_key>", methods=["POST"])
def refine_analysis(game_key):
    """
    Refines game analysis with user's own input.
    Updates the agent's memory profile.
    """
    data       = request.get_json()
    user_input = data.get("user_input", "")
    if not user_input.strip():
        return jsonify({"error": "user_input is required"}), 400

    original = CACHE["analyses"].get(game_key, {}).get("analysis", "")
    if not original:
        return jsonify({"error": "No analysis found for this game — run /api/analyse first"}), 404

    try:
        refined, mem_update = ai_engine.refine_with_user_input(original, user_input, game_key)
        odds = CACHE["pm_odds"].get(game_key, {})
        game = next(
            (g for g in CACHE["games"]
             if f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}" == game_key),
            {}
        )
        risk = risk_engine.compute_risk(refined, odds, game)

        # Update cache with refined version
        CACHE["analyses"][game_key]["analysis"] = refined
        CACHE["analyses"][game_key]["risk"]     = risk
        CACHE["risks"][game_key] = risk

        return jsonify({
            "game_key":   game_key,
            "refined":    refined,
            "risk":       risk,
            "mem_update": mem_update,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/memory")
def get_memory():
    """Returns the stored user reasoning profile."""
    return jsonify(ai_engine.load_user_profile())


@app.route("/api/summary")
def get_summary():
    """Returns tonight's full pick card — what the Telegram bot sends."""
    maybe_refresh()
    bets   = [(k, r) for k, r in CACHE["risks"].items() if r and r.get("pick") != "PASS"]
    passes = [(k, r) for k, r in CACHE["risks"].items() if r and r.get("pick") == "PASS"]
    total_units = sum(r.get("units", 0) for _, r in bets)
    return jsonify({
        "date":        datetime.now().strftime("%Y-%m-%d"),
        "total_games": len(CACHE["games"]),
        "bets":        len(bets),
        "passes":      len(passes),
        "total_units": total_units,
        "picks": [
            {
                "game":  k,
                "pick":  r.get("pick"),
                "conf":  r.get("conf"),
                "units": r.get("units"),
                "proj":  r.get("proj"),
                "edge":  r.get("edge"),
            }
            for k, r in CACHE["risks"].items() if r
        ],
    })


# ── Startup ───────────────────────────────────────────────────
if __name__ == "__main__":
    # Initial data load
    print("[main] Starting Hoops Oracle backend…")
    refresh_cache()

    # Start Telegram bot in background thread
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        bot_thread = threading.Thread(target=telegram_bot.run_bot, daemon=True)
        bot_thread.start()
        print("[main] Telegram bot thread started.")
    else:
        print("[main] No TELEGRAM_BOT_TOKEN — bot disabled.")

    # Start Flask
    port = int(os.environ.get("PORT", 8080))
    print(f"[main] Flask running on port {port}")
    app.run(host="0.0.0.0", port=port, debug=False)

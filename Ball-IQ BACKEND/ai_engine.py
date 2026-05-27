# ─────────────────────────────────────────────────────────────
#  hoops-oracle / ai_engine.py
#  Calls Claude API to analyse each game for O/U prediction
#  Adaptive reasoning — not rule-based
# ─────────────────────────────────────────────────────────────

import anthropic, os, json


client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))


def avg(lst):
    return round(sum(lst) / len(lst), 1) if lst else 0


def load_user_profile():
    """Load persisted user reasoning profile from file."""
    try:
        with open("memory.json", "r") as f:
            return json.load(f)
    except:
        return {"profile": "", "pastAnalyses": [], "feedbackCount": 0}


def save_user_profile(mem):
    """Persist user reasoning profile to file."""
    try:
        with open("memory.json", "w") as f:
            json.dump(mem, f, indent=2)
    except Exception as e:
        print(f"[ai_engine] save_user_profile error: {e}")


def analyse_game(game, odds, memory=None):
    """
    Sends game data + Polymarket odds to Claude for adaptive O/U analysis.
    Returns the raw analysis text string.
    """
    if memory is None:
        memory = load_user_profile()

    home = game["home_team"]["abbreviation"]
    away = game["visitor_team"]["abbreviation"]
    s    = game.get("stats", {})
    home_s = s.get("home", {})
    away_s = s.get("away", {})

    home_avg = avg(home_s.get("last5", []))
    away_avg = avg(away_s.get("last5", []))
    injuries = home_s.get("injuries", []) + away_s.get("injuries", [])

    profile_section = (
        f"\nUSER'S ANALYTICAL STYLE (learned from past feedback):\n{memory['profile']}"
        if memory.get("profile") else ""
    )
    past_section = (
        f"\nPAST ANALYSIS PATTERNS:\n" +
        "\n".join(f"- {a}" for a in memory.get("pastAnalyses", [])[-3:])
        if memory.get("pastAnalyses") else ""
    )

    system_prompt = f"""You are Hoops Oracle, an expert NBA Over/Under betting analyst.
You reason adaptively — not from mechanical rules, but from genuine basketball understanding.
You think contextually, weigh factors against each other, and reason like a sharp bettor.

CRITICAL: Always include a projected total in your analysis, e.g. "I project this game lands around 228 points."
Be explicit: say OVER, UNDER, or PASS. Use confidence language: strong lean / slight edge / marginal / too close.
If no clear edge exists, recommend PASS — protecting bankroll is part of the edge.
Keep analysis under 200 words. Be direct and sharp.
{profile_section}{past_section}"""

    user_message = f"""Analyse this NBA game for O/U betting:

MATCHUP: {game['visitor_team']['full_name']} @ {game['home_team']['full_name']}
GAME TIME: {game.get('status', 'TBD')}
POLYMARKET LINE: {odds.get('line')} | Over: {round(odds.get('overOdds', 0.5)*100)}% | Under: {round(odds.get('underOdds', 0.5)*100)}%
MARKET VOLUME: {odds.get('volume', '—')} | LINE MOVEMENT: {odds.get('movement', '→ 0.0')}

{home} (HOME): OffRtg {home_s.get('offRtg', '—')} | DefRtg {home_s.get('defRtg', '—')} | Pace {home_s.get('pace', '—')} | Last 5 avg: {home_avg} pts
{away} (AWAY): OffRtg {away_s.get('offRtg', '—')} | DefRtg {away_s.get('defRtg', '—')} | Pace {away_s.get('pace', '—')} | Last 5 avg: {away_avg} pts
Combined last 5 avg: {round(home_avg + away_avg, 1)} pts
Pace differential: {round(home_s.get('pace', 0) - away_s.get('pace', 0), 1)}
Injuries: {', '.join(injuries) if injuries else 'None reported'}

Reason through this matchup and give your honest O/U analysis."""

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=600,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return response.content[0].text


def refine_with_user_input(original_analysis, user_input, game_key):
    """
    Refines the agent's analysis using the user's own thinking.
    Also extracts a memory update to persist the user's reasoning style.
    Returns (refined_text, memory_update_sentence).
    """
    memory = load_user_profile()

    system_prompt = """You are Hoops Oracle. The user has reviewed your analysis and added their own thoughts.
Incorporate their input, challenge or confirm your original take, and produce a refined final analysis.
Always include a projected total. Be explicit: OVER, UNDER, or PASS.
Keep refined analysis under 180 words.
Then on a new line write exactly:
MEMORY_UPDATE: [one sentence capturing what this tells you about how this user thinks about NBA O/U markets]"""

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=500,
        system=system_prompt,
        messages=[{
            "role": "user",
            "content": f"ORIGINAL ANALYSIS:\n{original_analysis}\n\nUSER'S INPUT:\n{user_input}\n\nRefine the analysis incorporating their thinking."
        }],
    )
    full_text = response.content[0].text
    parts = full_text.split("MEMORY_UPDATE:")
    refined = parts[0].strip()
    mem_update = parts[1].strip() if len(parts) > 1 else ""

    if mem_update:
        memory["profile"] = (
            f"{memory['profile']}\n- {mem_update}" if memory["profile"]
            else f"- {mem_update}"
        )
        memory["pastAnalyses"] = (memory.get("pastAnalyses", []) + [f"{game_key}: {mem_update}"])[-10:]
        memory["feedbackCount"] = memory.get("feedbackCount", 0) + 1
        save_user_profile(memory)

    return refined, mem_update

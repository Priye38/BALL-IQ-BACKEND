# ─────────────────────────────────────────────────────────────
#  hoops-oracle / nba_fetcher.py
#  Wraps nba_api endpoints — all NBA data fetched here
#  Called by main.py to serve the dashboard and feed the AI engine
# ─────────────────────────────────────────────────────────────

from nba_api.live.nba.endpoints import scoreboard
from nba_api.stats.endpoints import (
    leaguedashteamstats,
    playergamelog,
    teamgamelog,
    commonteamroster,
    leaguedashplayerstats,
    leagueinjuriesv2,
)
from nba_api.stats.static import teams as nba_teams_static
import time, datetime, json


# ── Helper ────────────────────────────────────────────────────
def safe_call(fn, *args, retries=3, **kwargs):
    """Retry wrapper for nba_api calls (rate-limited endpoint)."""
    for i in range(retries):
        try:
            return fn(*args, **kwargs)
            break
        except Exception as e:
            if i < retries - 1:
                time.sleep(2)
            else:
                raise e


def today_str():
    return datetime.date.today().strftime("%Y-%m-%d")


# ── 1. Today's games ──────────────────────────────────────────
def get_todays_games():
    """
    Returns list of today's NBA games with scores if live/final.
    Uses nba_api live scoreboard endpoint.
    """
    try:
        board = scoreboard.ScoreBoard()
        data  = board.get_dict()
        games_raw = data.get("scoreboard", {}).get("games", [])

        games = []
        for g in games_raw:
            games.append({
                "id":                g.get("gameId"),
                "status":            g.get("gameStatusText", "Scheduled"),
                "status_code":       g.get("gameStatus"),      # 1=pre 2=live 3=final
                "date":              g.get("gameEt", "")[:10],
                "home_team": {
                    "id":           g["homeTeam"]["teamId"],
                    "abbreviation": g["homeTeam"]["teamTricode"],
                    "city":         g["homeTeam"]["teamCity"],
                    "name":         g["homeTeam"]["teamName"],
                    "full_name":    f"{g['homeTeam']['teamCity']} {g['homeTeam']['teamName']}",
                    "wins":         g["homeTeam"].get("wins", 0),
                    "losses":       g["homeTeam"].get("losses", 0),
                },
                "visitor_team": {
                    "id":           g["awayTeam"]["teamId"],
                    "abbreviation": g["awayTeam"]["teamTricode"],
                    "city":         g["awayTeam"]["teamCity"],
                    "name":         g["awayTeam"]["teamName"],
                    "full_name":    f"{g['awayTeam']['teamCity']} {g['awayTeam']['teamName']}",
                    "wins":         g["awayTeam"].get("wins", 0),
                    "losses":       g["awayTeam"].get("losses", 0),
                },
                "home_team_score":    g["homeTeam"].get("score", 0),
                "visitor_team_score": g["awayTeam"].get("score", 0),
            })
        return games

    except Exception as e:
        print(f"[nba_fetcher] get_todays_games error: {e}")
        return []


# ── 2. Team stats (season averages) ──────────────────────────
def get_team_stats(season="2024-25"):
    """
    Returns offensive/defensive ratings, pace, and more for all teams.
    Comes from LeagueDashTeamStats — the richest free endpoint.
    """
    try:
        stats = safe_call(
            leaguedashteamstats.LeagueDashTeamStats,
            season=season,
            measure_type_detailed_defense="Advanced",
            per_mode_simple="PerGame",
        )
        df = stats.get_data_frames()[0]

        result = {}
        for _, row in df.iterrows():
            result[row["TEAM_ID"]] = {
                "team_id":   int(row["TEAM_ID"]),
                "team_name": row["TEAM_NAME"],
                "off_rtg":   round(float(row.get("OFF_RATING", 0)), 1),
                "def_rtg":   round(float(row.get("DEF_RATING", 0)), 1),
                "net_rtg":   round(float(row.get("NET_RATING", 0)), 1),
                "pace":      round(float(row.get("PACE", 0)), 1),
                "ts_pct":    round(float(row.get("TS_PCT", 0)), 3),
                "wins":      int(row.get("W", 0)),
                "losses":    int(row.get("L", 0)),
            }
        return result

    except Exception as e:
        print(f"[nba_fetcher] get_team_stats error: {e}")
        return {}


# ── 3. Team last-N game log ───────────────────────────────────
def get_team_last_n(team_id, n=10, season="2024-25"):
    """
    Returns last N game scores for a team — used for scoring trend analysis.
    """
    try:
        log = safe_call(
            teamgamelog.TeamGameLog,
            team_id=team_id,
            season=season,
        )
        df = log.get_data_frames()[0].head(n)
        return [int(pts) for pts in df["PTS"].tolist()]
    except Exception as e:
        print(f"[nba_fetcher] get_team_last_n error (team {team_id}): {e}")
        return []


# ── 4. Player stats (season averages) ────────────────────────
def get_player_stats(season="2024-25"):
    """
    Returns scoring averages for all players — used for impact analysis.
    """
    try:
        stats = safe_call(
            leaguedashplayerstats.LeagueDashPlayerStats,
            season=season,
            per_mode_simple="PerGame",
        )
        df = stats.get_data_frames()[0]
        result = {}
        for _, row in df.iterrows():
            result[int(row["PLAYER_ID"])] = {
                "player_id":   int(row["PLAYER_ID"]),
                "player_name": row["PLAYER_NAME"],
                "team_id":     int(row["TEAM_ID"]),
                "pts":         round(float(row.get("PTS", 0)), 1),
                "reb":         round(float(row.get("REB", 0)), 1),
                "ast":         round(float(row.get("AST", 0)), 1),
                "fg_pct":      round(float(row.get("FG_PCT", 0)), 3),
                "fg3_pct":     round(float(row.get("FG3_PCT", 0)), 3),
                "min":         round(float(row.get("MIN", 0)), 1),
                "games":       int(row.get("GP", 0)),
            }
        return result
    except Exception as e:
        print(f"[nba_fetcher] get_player_stats error: {e}")
        return {}


# ── 5. Injury report ─────────────────────────────────────────
def get_injuries():
    """
    Returns current NBA injury report.
    """
    try:
        inj = safe_call(leagueinjuriesv2.LeagueInjuriesV2)
        df  = inj.get_data_frames()[0]
        result = {}
        for _, row in df.iterrows():
            tid = row.get("TEAM_ID")
            if tid not in result:
                result[tid] = []
            result[tid].append({
                "player":  row.get("PLAYER_NAME", ""),
                "status":  row.get("RETURN_DATE", ""),
                "comment": row.get("COMMENT", ""),
            })
        return result
    except Exception as e:
        print(f"[nba_fetcher] get_injuries error: {e}")
        return {}


# ── 6. Full game enrichment ───────────────────────────────────
def enrich_games(games, team_stats, injuries):
    """
    Attaches team stats and injury info to each game object.
    This is what the AI engine and risk manager receive.
    """
    # Build a lookup: abbreviation -> team_id
    all_teams  = nba_teams_static.get_teams()
    abbr_to_id = {t["abbreviation"]: t["id"] for t in all_teams}

    enriched = []
    for g in games:
        home_abbr = g["home_team"]["abbreviation"]
        away_abbr = g["visitor_team"]["abbreviation"]
        home_id   = abbr_to_id.get(home_abbr)
        away_id   = abbr_to_id.get(away_abbr)

        home_stats = team_stats.get(home_id, {})
        away_stats = team_stats.get(away_id, {})
        home_inj   = injuries.get(home_id, [])
        away_inj   = injuries.get(away_id, [])

        g["stats"] = {
            "home": {
                "offRtg":   home_stats.get("off_rtg", 0),
                "defRtg":   home_stats.get("def_rtg", 0),
                "pace":     home_stats.get("pace", 0),
                "netRtg":   home_stats.get("net_rtg", 0),
                "last5":    get_team_last_n(home_id, 5) if home_id else [],
                "injuries": [f"{p['player']} ({p['status'] or 'out'})" for p in home_inj],
            },
            "away": {
                "offRtg":   away_stats.get("off_rtg", 0),
                "defRtg":   away_stats.get("def_rtg", 0),
                "pace":     away_stats.get("pace", 0),
                "netRtg":   away_stats.get("net_rtg", 0),
                "last5":    get_team_last_n(away_id, 5) if away_id else [],
                "injuries": [f"{p['player']} ({p['status'] or 'out'})" for p in away_inj],
            },
        }
        enriched.append(g)

    return enriched

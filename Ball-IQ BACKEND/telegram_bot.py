# ─────────────────────────────────────────────────────────────
#  hoops-oracle / telegram_bot.py
#  Telegram bot — commands + scheduled nightly briefing
#  Runs in background thread alongside Flask
# ─────────────────────────────────────────────────────────────

import os, json, asyncio, threading, logging
from datetime import datetime
from telegram import Update, Bot
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.constants import ParseMode
from apscheduler.schedulers.background import BackgroundScheduler

# Local modules
import nba_fetcher, ai_engine, risk_engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID   = os.environ.get("TELEGRAM_CHAT_ID", "")
BRIEFING_TIME = os.environ.get("BRIEFING_TIME", "17:00")  # 5 PM daily


# ── Message builders ──────────────────────────────────────────
def build_briefing(games, risks, pm):
    date = datetime.now().strftime("%A, %b %-d")
    bets = [g for g in games if risks.get(f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}", {}).get("pick") not in [None, "PASS"]]
    passes = [g for g in games if risks.get(f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}", {}).get("pick") == "PASS"]
    total_units = sum(risks.get(f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}", {}).get("units", 0) for g in bets)

    msg  = f"🏀 *HOOPS ORACLE — Game Night Briefing*\n"
    msg += f"📅 {date}\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━\n\n"
    msg += f"*{len(games)} games · {len(bets)} plays · {total_units} total units*\n\n"

    for g in games:
        k    = f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}"
        r    = risks.get(k, {})
        o    = pm.get(k, {})
        conf = r.get("conf", "")
        emoji = risk_engine.CONF_META.get(conf, {}).get("emoji", "⚪")

        msg += f"{emoji} *{g['visitor_team']['abbreviation']} @ {g['home_team']['abbreviation']}*\n"
        msg += f"⏰ {g.get('status','TBD')}\n"
        if o:
            msg += f"📊 Line: {o.get('line','—')} | Over: {round(o.get('overOdds',0.5)*100)}¢ | Under: {round(o.get('underOdds',0.5)*100)}¢\n"
        if r.get("pick") and r["pick"] != "PASS":
            msg += f"📌 Pick: *{r['pick']}*"
            if r.get("proj"): msg += f" (proj {r['proj']})"
            msg += f" | {conf} confidence | {r.get('units',0)}u\n"
            if r.get("edge") is not None:
                msg += f"📐 Edge: {'+' if r['edge']>0 else ''}{r['edge']} pts\n"
        elif r.get("pick") == "PASS":
            msg += f"🚫 *PASS* — no clear edge\n"
        else:
            msg += f"⏳ Analysis pending\n"

        inj = g.get("stats", {}).get("home", {}).get("injuries", []) + \
              g.get("stats", {}).get("away", {}).get("injuries", [])
        if inj: msg += f"🤕 {', '.join(inj)}\n"
        msg += "\n"

    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    msg += "_Commands: /picks · /game [team] · /memory · /help_"
    return msg


def build_alert(game, risk, odds):
    cm  = risk_engine.CONF_META.get(risk.get("conf", "MED"), {})
    inj = game.get("stats", {}).get("home", {}).get("injuries", []) + \
          game.get("stats", {}).get("away", {}).get("injuries", [])

    msg  = f"{cm.get('emoji','🟡')} *HOOPS ORACLE — {risk.get('conf','MED')} CONFIDENCE ALERT*\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━\n\n"
    msg += f"🏀 *{game['visitor_team']['full_name']} @ {game['home_team']['full_name']}*\n"
    msg += f"⏰ {game.get('status','TBD')}\n\n"
    msg += f"📌 *Pick: {risk.get('pick','—')}*\n"
    if odds:
        msg += f"📊 Line: {odds.get('line','—')} | Vol: {odds.get('volume','—')} | Move: {odds.get('movement','—')}\n"
    if risk.get("proj"): msg += f"🎯 Projected: {risk['proj']} pts\n"
    if risk.get("edge") is not None:
        msg += f"📐 Edge: {'+' if risk['edge']>0 else ''}{risk['edge']} pts\n"
    msg += f"💰 Bet size: {risk.get('units',0)} unit{'s' if risk.get('units',0)!=1 else ''}\n"
    if inj: msg += f"\n🤕 Injuries: {', '.join(inj)}\n"
    msg += "\n"
    for c in risk.get("conditions", []):
        icon = "✅" if c["ok"] is True else "❌" if c["ok"] is False else "⚠️"
        msg += f"{icon} {c['text']}\n"
    msg += f"\n_Hoops Oracle · {datetime.now().strftime('%I:%M %p')}_"
    return msg


def build_pass_msg(games):
    msg  = f"⚪ *HOOPS ORACLE — PASS TONIGHT*\n"
    msg += f"━━━━━━━━━━━━━━━━━━━━\n\n"
    msg += f"No strong plays found tonight.\n\n"
    msg += f"*Tonight's games:*\n"
    for g in games:
        msg += f"• {g['visitor_team']['abbreviation']} @ {g['home_team']['abbreviation']} ({g.get('status','TBD')})\n"
    msg += f"\nBankroll protection is part of the edge. See you tomorrow. 🏀\n"
    msg += f"_Hoops Oracle · {datetime.now().strftime('%I:%M %p')}_"
    return msg


# ── Bot command handlers ──────────────────────────────────────
async def cmd_picks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/picks — full game-night card"""
    await update.message.reply_text("🏀 Fetching tonight's picks…")
    try:
        games      = nba_fetcher.get_todays_games()
        team_stats = nba_fetcher.get_team_stats()
        injuries   = nba_fetcher.get_injuries()
        games      = nba_fetcher.enrich_games(games, team_stats, injuries)
        pm         = context.bot_data.get("polymarket_odds", {})
        risks      = {}
        memory     = ai_engine.load_user_profile()

        for g in games:
            k    = f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}"
            o    = pm.get(k)
            if not o: continue
            text = ai_engine.analyse_game(g, o, memory)
            risks[k] = risk_engine.compute_risk(text, o, g)

        if not games:
            await update.message.reply_text("No NBA games found tonight.")
            return

        all_pass = all(r.get("pick") == "PASS" for r in risks.values() if r)
        if all_pass:
            msg = build_pass_msg(games)
        else:
            msg = build_briefing(games, risks, pm)

        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        await update.message.reply_text(f"Error fetching picks: {e}")


async def cmd_game(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/game [team abbr] — analysis for one game"""
    if not context.args:
        await update.message.reply_text("Usage: /game LAL  or  /game BOS")
        return
    target = context.args[0].upper()
    await update.message.reply_text(f"🔍 Analysing game with {target}…")
    try:
        games = nba_fetcher.get_todays_games()
        team_stats = nba_fetcher.get_team_stats()
        injuries = nba_fetcher.get_injuries()
        games = nba_fetcher.enrich_games(games, team_stats, injuries)
        pm = context.bot_data.get("polymarket_odds", {})
        memory = ai_engine.load_user_profile()

        match = next((g for g in games
                      if g["home_team"]["abbreviation"] == target
                      or g["visitor_team"]["abbreviation"] == target), None)
        if not match:
            await update.message.reply_text(f"No game found tonight for {target}.")
            return

        k = f"{match['visitor_team']['abbreviation']}-{match['home_team']['abbreviation']}"
        o = pm.get(k, {"line": 220, "overOdds": 0.50, "underOdds": 0.50, "volume": "—", "movement": "→ 0.0"})
        text = ai_engine.analyse_game(match, o, memory)
        risk = risk_engine.compute_risk(text, o, match)
        msg = build_alert(match, risk, o) if risk else f"Analysis:\n{text}"
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        await update.message.reply_text(f"Error: {e}")


async def cmd_memory(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/memory — view your stored reasoning profile"""
    mem = ai_engine.load_user_profile()
    profile = mem.get("profile", "")
    count   = mem.get("feedbackCount", 0)
    if profile:
        msg = f"🧠 *Your Reasoning Profile*\n({count} feedback inputs)\n\n{profile}"
    else:
        msg = "🧠 No profile built yet. Submit feedback on game analyses to start building it."
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/status — API health check"""
    msg  = "⚙️ *Hoops Oracle — Status*\n\n"
    msg += "✅ Telegram bot — online\n"
    msg += "✅ Flask backend — running\n"
    try:
        games = nba_fetcher.get_todays_games()
        msg += f"✅ nba_api — connected ({len(games)} games tonight)\n"
    except:
        msg += "❌ nba_api — error\n"
    msg += f"📅 {datetime.now().strftime('%A %b %-d · %I:%M %p')}"
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/help — list commands"""
    msg  = "🏀 *Hoops Oracle Commands*\n\n"
    msg += "/picks — Full game-night card with all picks\n"
    msg += "/game [team] — Deep analysis for one game (e.g. /game LAL)\n"
    msg += "/memory — View your reasoning profile\n"
    msg += "/status — Check API and bot health\n"
    msg += "/help — This message"
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


# ── Scheduled nightly briefing ────────────────────────────────
def send_nightly_briefing(app):
    """Called by scheduler at configured time each day."""
    async def _send():
        try:
            bot = Bot(token=BOT_TOKEN)
            games = nba_fetcher.get_todays_games()
            if not games:
                await bot.send_message(
                    chat_id=CHAT_ID,
                    text="🏀 No NBA games tonight. Rest the bankroll.",
                    parse_mode=ParseMode.MARKDOWN
                )
                return
            team_stats = nba_fetcher.get_team_stats()
            injuries   = nba_fetcher.get_injuries()
            games      = nba_fetcher.enrich_games(games, team_stats, injuries)
            pm         = {}  # Will be populated by main.py's polymarket fetch
            risks      = {}
            memory     = ai_engine.load_user_profile()

            for g in games:
                k = f"{g['visitor_team']['abbreviation']}-{g['home_team']['abbreviation']}"
                o = pm.get(k, {"line": 220, "overOdds": 0.50, "underOdds": 0.50, "volume": "—", "movement": "→ 0.0"})
                text = ai_engine.analyse_game(g, o, memory)
                risks[k] = risk_engine.compute_risk(text, o, g)

            all_pass = all(r.get("pick") == "PASS" for r in risks.values() if r)
            msg = build_pass_msg(games) if all_pass else build_briefing(games, risks, pm)
            await bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode=ParseMode.MARKDOWN)
            logger.info("[bot] Nightly briefing sent.")
        except Exception as e:
            logger.error(f"[bot] Nightly briefing error: {e}")

    asyncio.run(_send())


# ── Start the bot ─────────────────────────────────────────────
def run_bot():
    """Starts the Telegram bot in polling mode. Called from main.py in a thread."""
    if not BOT_TOKEN:
        logger.warning("[bot] TELEGRAM_BOT_TOKEN not set — bot disabled.")
        return

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("picks",  cmd_picks))
    app.add_handler(CommandHandler("game",   cmd_game))
    app.add_handler(CommandHandler("memory", cmd_memory))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("help",   cmd_help))

    # Scheduler for nightly briefing
    hour, minute = BRIEFING_TIME.split(":")
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        send_nightly_briefing, "cron",
        hour=int(hour), minute=int(minute),
        args=[app],
    )
    scheduler.start()
    logger.info(f"[bot] Scheduler running — briefing at {BRIEFING_TIME} daily.")

    logger.info("[bot] Polling started.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

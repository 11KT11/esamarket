import asyncio
import json
import os
import sys
import unicodedata
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.price_engine import process_player, calc_goal_bonus
from scraper.flashscore import scrape_legia_last_matches

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

LEGIA_DERBIES = {
    "lech": "wielkie_derby",
    "lech poznan": "wielkie_derby",
    "widzew": "derby",
    "widzew lodz": "derby",
    "rakow": "derby",
    "rakow czestochowa": "derby",
    "gornik": "rywalizacja",
    "gornik zabrze": "rywalizacja",
}


def load_json(filename):
    with open(os.path.join(DATA_DIR, filename), "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(filename, data):
    with open(os.path.join(DATA_DIR, filename), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def strip_accents(text):
    nfkd = unicodedata.normalize('NFKD', text)
    out = ""
    for c in nfkd:
        if unicodedata.category(c) == 'Mn':
            continue
        if c == '\u0142':
            out += 'l'
        elif c == '\u0141':
            out += 'L'
        else:
            out += c
    return out


def normalize(text):
    return strip_accents(text.lower().strip())


def find_opponent_tier(match_data, clubs):
    home = normalize(match_data.get("home_team", ""))
    away = normalize(match_data.get("away_team", ""))
    opponent_name = away if "legia" in home else home
    for club in clubs:
        club_norm = normalize(club["name"])
        club_short = normalize(club["short"])
        if club_norm in opponent_name or opponent_name in club_norm:
            return club["tier"]
        if club_short in opponent_name:
            return club["tier"]
        first_word = club_norm.split()[0]
        if len(first_word) > 3 and first_word in opponent_name:
            return club["tier"]
    print("[recalc] WARNING: Unknown opponent, defaulting to B")
    return "B"


def find_derby_tier(match_data):
    home = normalize(match_data.get("home_team", ""))
    away = normalize(match_data.get("away_team", ""))
    opponent_name = away if "legia" in home else home
    for key, tier in LEGIA_DERBIES.items():
        if key in opponent_name:
            return tier
    return "none"


def match_player_name(scraped_name, player_name):
    scraped = normalize(scraped_name)
    db_name = normalize(player_name)
    db_parts = db_name.split()
    scraped_parts = scraped.replace(".", "").split()
    if scraped == db_name:
        return True
    if len(scraped_parts) >= 2 and len(db_parts) >= 2:
        scraped_surname = scraped_parts[0]
        scraped_initial = scraped_parts[-1][:1]
        db_surname = db_parts[-1]
        db_initial = db_parts[0][:1]
        if scraped_surname == db_surname and scraped_initial == db_initial:
            return True
    return False


def determine_match_result(match_data):
    home = normalize(match_data.get("home_team", ""))
    hs = match_data.get("home_score", 0)
    aws = match_data.get("away_score", 0)
    legia_is_home = "legia" in home
    if hs == aws:
        return "draw"
    elif (legia_is_home and hs > aws) or (not legia_is_home and aws > hs):
        return "win"
    else:
        return "loss"


def find_manual_goals(match_data, manual_goals):
    """Find matching manual goal entry for this match."""
    home = normalize(match_data.get("home_team", ""))
    away = normalize(match_data.get("away_team", ""))

    for mg in manual_goals:
        mg_match = normalize(mg.get("match", ""))
        # Check if both team names appear in the manual entry
        home_word = home.split()[0] if home else ""
        away_word = away.split()[0] if away else ""

        if len(home_word) > 3 and home_word in mg_match and len(away_word) > 3 and away_word in mg_match:
            return mg
        # Also check if "legia" and opponent are in there
        if "legia" in mg_match:
            opp = away if "legia" in home else home
            opp_word = opp.split()[0]
            if len(opp_word) > 3 and opp_word in mg_match:
                return mg
    return None


def build_goal_bonuses_for_player(player_name, manual_match, match_data):
    """Build goal context bonuses from manual goal data."""
    if not manual_match or not manual_match.get("goals"):
        return None

    legia_is_home = manual_match.get("legia_home", True)
    final_parts = manual_match.get("final_score", "0:0").split(":")
    final_h = int(final_parts[0]) if len(final_parts) == 2 else 0
    final_a = int(final_parts[1]) if len(final_parts) == 2 else 0

    player_surname = normalize(player_name).split()[-1] if player_name else ""

    bonuses = []
    for goal in manual_match["goals"]:
        scorer = normalize(goal.get("scorer", ""))
        # Match by surname
        if player_surname not in scorer and scorer not in player_surname:
            continue

        # Parse score_after
        sa_parts = goal.get("score_after", "0:0").split(":")
        sa_h = int(sa_parts[0]) if len(sa_parts) == 2 else 0
        sa_a = int(sa_parts[1]) if len(sa_parts) == 2 else 0

        # Calculate score before this goal
        if legia_is_home:
            sb_h = sa_h - 1
            sb_a = sa_a
        else:
            sb_h = sa_h
            sb_a = sa_a - 1

        ctx = {
            "minute": goal.get("minute", 45),
            "score_before_home": max(0, sb_h),
            "score_before_away": max(0, sb_a),
            "score_after_home": sa_h,
            "score_after_away": sa_a,
            "final_home": final_h,
            "final_away": final_a,
            "legia_is_home": legia_is_home,
        }

        bonus_val, bonus_breakdown = calc_goal_bonus(ctx)
        print("    GOAL: " + player_name + " " + str(goal.get("minute", "?")) + "' " + goal.get("score_after", "?") + " bonus=" + str(bonus_val) + " " + str(bonus_breakdown))
        bonuses.append((bonus_val, bonus_breakdown))

    return bonuses if bonuses else None


async def run_recalc():
    print("=" * 60)
    print("  esamarket — MONDAY RECALC")
    print("  " + datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("=" * 60)

    players = load_json("players.json")
    clubs = load_json("clubs.json")
    price_history = load_json("price_history.json")
    matches_history = load_json("matches.json")
    manual_goals = load_json("goals.json")

    print("\n[1/4] Scraping FlashScore (ratings only)...")
    try:
        scraped_matches = await scrape_legia_last_matches(match_count=2)
    except Exception as e:
        print("[ERROR] Scraping failed: " + str(e))
        return

    if not scraped_matches:
        print("[INFO] No matches found.")
        return

    processed_urls = {m.get("url") for m in matches_history}
    new_matches = [m for m in scraped_matches if m.get("url") not in processed_urls]

    if not new_matches:
        print("[INFO] No new matches to process.")
        return

    print("\n[2/4] Processing " + str(len(new_matches)) + " new match(es)...")

    for match_data in new_matches:
        print("\n  " + match_data["home_team"] + " " + str(match_data["home_score"]) + ":" + str(match_data["away_score"]) + " " + match_data["away_team"])
        opponent_tier = find_opponent_tier(match_data, clubs)
        match_result = determine_match_result(match_data)
        derby_tier = find_derby_tier(match_data)

        # Find manual goals for this match
        manual_match = find_manual_goals(match_data, manual_goals)
        if manual_match:
            goal_count = len(manual_match.get("goals", []))
            print("  Manual goals found: " + str(goal_count))
        else:
            print("  No manual goals entry (add to data/goals.json)")

        derby_label = ""
        if derby_tier != "none":
            derby_label = " | DERBY: " + derby_tier.upper()
        print("  Opponent tier: " + opponent_tier + ", Result: " + match_result + derby_label)

        if not match_data["players"]:
            print("  WARNING: No player ratings found!")
            continue

        match_updates = []
        matched_count = 0
        unmatched = []

        for sp in match_data["players"]:
            matched = None
            for p in players:
                if match_player_name(sp["name"], p["name"]):
                    matched = p
                    break
            if not matched:
                unmatched.append(sp["name"])
                continue

            matched_count += 1

            # Build goal bonuses from manual data
            goal_bonuses = build_goal_bonuses_for_player(matched["name"], manual_match, match_data)

            update = process_player(
                player=matched, rating=sp["rating"],
                opponent_tier=opponent_tier, competition="ekstraklasa",
                derby_tier=derby_tier, goal_bonuses=goal_bonuses,
            )

            matched["price"] = update["new_price"]
            matched["games"] = matched.get("games", 0) + 1
            match_updates.append(update)

            arrow = "+" if update["change_pct"] >= 0 else ""
            print("    " + update["player_name"].ljust(22) + " rtg:" + str(sp["rating"]) + "  " + str(update["old_price"]) + " -> " + str(update["new_price"]) + " (" + arrow + str(round(update["change_pct"]*100, 1)) + "%)" + "  a:" + str(update["alpha"]))

        print("  Matched: " + str(matched_count) + " | Unmatched: " + str(len(unmatched)))

        now = datetime.now(timezone.utc).isoformat()
        matches_history.append({
            "url": match_data["url"],
            "home_team": match_data["home_team"],
            "away_team": match_data["away_team"],
            "home_score": match_data["home_score"],
            "away_score": match_data["away_score"],
            "opponent_tier": opponent_tier,
            "derby_tier": derby_tier,
            "result": match_result,
            "updates": match_updates,
            "processed_at": now,
        })
        for update in match_updates:
            price_history.append({
                "player_id": update["player_id"],
                "player_name": update["player_name"],
                "price": update["new_price"],
                "change_pct": update["change_pct"],
                "source": "match",
                "recorded_at": now,
            })

    print("\n[3/4] Saving...")
    save_json("players.json", players)
    save_json("price_history.json", price_history)
    save_json("matches.json", matches_history)

    print("\n[4/4] Done!")
    print("\n  CURRENT PRICES:")
    for p in sorted(players, key=lambda x: x["price"], reverse=True):
        print("    " + p["name"].ljust(22) + " " + str(round(p["price"], 2)).rjust(8) + " EWP")


if __name__ == "__main__":
    asyncio.run(run_recalc())

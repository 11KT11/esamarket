import asyncio
import json
import os
import sys
import unicodedata
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.price_engine import process_player
from scraper.flashscore import scrape_legia_last_matches

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def load_json(filename):
    with open(os.path.join(DATA_DIR, filename), "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(filename, data):
    with open(os.path.join(DATA_DIR, filename), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def strip_accents(text):
    """Remove Polish/special characters: ł->l, ą->a, ś->s etc."""
    nfkd = unicodedata.normalize('NFKD', text)
    out = ""
    for c in nfkd:
        if unicodedata.category(c) == 'Mn':
            continue
        if c == '\u0142':  # ł
            out += 'l'
        elif c == '\u0141':  # Ł
            out += 'L'
        else:
            out += c
    return out


def normalize(text):
    """Lowercase + strip accents for matching."""
    return strip_accents(text.lower().strip())


def find_opponent_tier(match_data, clubs):
    home = normalize(match_data.get("home_team", ""))
    away = normalize(match_data.get("away_team", ""))
    opponent_name = away if "legia" in home else home

    for club in clubs:
        club_norm = normalize(club["name"])
        club_short = normalize(club["short"])
        # Check if club name is contained in opponent or vice versa
        if club_norm in opponent_name or opponent_name in club_norm:
            return club["tier"]
        # Check short name
        if club_short in opponent_name:
            return club["tier"]
        # Check first word (e.g. "lech" in "lech poznan")
        first_word = club_norm.split()[0]
        if len(first_word) > 3 and first_word in opponent_name:
            return club["tier"]

    print("[recalc] WARNING: Unknown opponent '" + match_data.get("home_team", "") + "/" + match_data.get("away_team", "") + "', defaulting to B")
    return "B"


def match_player_name(scraped_name, player_name):
    """
    Match FlashScore name to our DB.
    FlashScore: "Wszołek P.", "Elitim J.", "Kapustka B."
    Our DB: "Pawel Wszolek", "Juergen Elitim", "Bartosz Kapustka"
    """
    scraped = normalize(scraped_name)
    db_name = normalize(player_name)
    db_parts = db_name.split()

    # Exact match
    if scraped == db_name:
        return True

    # FlashScore format: "Surname X." -> check if surname matches last name in DB
    scraped_parts = scraped.replace(".", "").split()
    if len(scraped_parts) >= 1 and len(db_parts) >= 2:
        scraped_surname = scraped_parts[0]
        db_surname = db_parts[-1]

        # Direct surname match
        if scraped_surname == db_surname:
            return True

        # Check if scraped surname matches first name (rare but happens)
        if scraped_surname == db_parts[0]:
            return True

    # Last name from DB contained in scraped name
    if len(db_parts) >= 2 and db_parts[-1] in scraped:
        return True

    # First name initial match: "J." matches "Juergen"
    if len(scraped_parts) >= 2 and len(db_parts) >= 2:
        scraped_initial = scraped_parts[-1][:1] if len(scraped_parts[-1]) <= 2 else ""
        db_initial = db_parts[0][:1]
        scraped_surname = scraped_parts[0]
        db_surname = db_parts[-1]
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


async def run_recalc():
    print("=" * 60)
    print("  esamarket — MONDAY RECALC")
    print("  " + datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("=" * 60)

    players = load_json("players.json")
    clubs = load_json("clubs.json")
    price_history = load_json("price_history.json")
    matches_history = load_json("matches.json")

    print("\n[1/4] Scraping FlashScore...")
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
        print("  Opponent tier: " + opponent_tier + ", Result: " + match_result)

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
            goals = sp.get("goals", 0)
            is_decisive = False
            if goals > 0 and match_result == "win":
                margin = abs(match_data["home_score"] - match_data["away_score"])
                if margin <= goals:
                    is_decisive = True

            update = process_player(
                player=matched, rating=sp["rating"],
                opponent_tier=opponent_tier, competition="ekstraklasa",
                is_derby=False, is_decisive_goal=is_decisive, is_extra_time_goal=False,
            )

            matched["price"] = update["new_price"]
            matched["games"] = matched.get("games", 0) + 1
            matched["goals"] = matched.get("goals", 0) + goals
            matched["assists"] = matched.get("assists", 0) + sp.get("assists", 0)
            match_updates.append(update)

            arrow = "+" if update["change_pct"] >= 0 else ""
            print("    " + update["player_name"].ljust(22) + " rtg:" + str(sp["rating"]) + "  " + str(update["old_price"]) + " -> " + str(update["new_price"]) + " (" + arrow + str(round(update["change_pct"]*100, 1)) + "%)")

        print("  Matched: " + str(matched_count) + " | Unmatched (opponent/unknown): " + str(len(unmatched)))
        if unmatched:
            print("  Unmatched names: " + ", ".join(unmatched[:10]))

        now = datetime.now(timezone.utc).isoformat()
        matches_history.append({
            "url": match_data["url"],
            "home_team": match_data["home_team"],
            "away_team": match_data["away_team"],
            "home_score": match_data["home_score"],
            "away_score": match_data["away_score"],
            "opponent_tier": opponent_tier,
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

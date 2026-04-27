import asyncio
import json
import os
import sys
from datetime import datetime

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


def find_opponent_tier(match_data, clubs):
    home = match_data.get("home_team", "").lower()
    away = match_data.get("away_team", "").lower()
    opponent_name = away if "legia" in home else home
    for club in clubs:
        if club["name"].lower() in opponent_name or opponent_name in club["name"].lower():
            return club["tier"]
        if club["short"].lower() in opponent_name:
            return club["tier"]
    print(f"[recalc] WARNING: Unknown opponent '{opponent_name}', defaulting to B")
    return "B"


def match_player_name(scraped_name, player_name):
    scraped = scraped_name.lower().strip()
    db_parts = player_name.lower().strip().split()
    if scraped == player_name.lower().strip():
        return True
    if len(db_parts) >= 2 and db_parts[-1] in scraped:
        return True
    if len(db_parts) >= 2:
        initial = db_parts[0][0] + "."
        if f"{initial} {db_parts[-1]}".lower() == scraped:
            return True
    return False


def determine_match_result(match_data):
    home = match_data.get("home_team", "").lower()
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
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("=" * 60)

    players = load_json("players.json")
    clubs = load_json("clubs.json")
    price_history = load_json("price_history.json")
    matches_history = load_json("matches.json")

    print("\n[1/4] Scraping FlashScore...")
    try:
        scraped_matches = await scrape_legia_last_matches(match_count=2)
    except Exception as e:
        print(f"[ERROR] Scraping failed: {e}")
        return

    if not scraped_matches:
        print("[INFO] No matches found.")
        return

    processed_urls = {m.get("url") for m in matches_history}
    new_matches = [m for m in scraped_matches if m.get("url") not in processed_urls]

    if not new_matches:
        print("[INFO] No new matches to process.")
        return

    print(f"\n[2/4] Processing {len(new_matches)} new match(es)...")

    for match_data in new_matches:
        print(f"\n  {match_data['home_team']} {match_data['home_score']}:{match_data['away_score']} {match_data['away_team']}")
        opponent_tier = find_opponent_tier(match_data, clubs)
        match_result = determine_match_result(match_data)
        print(f"  Opponent tier: {opponent_tier}, Result: {match_result}")

        if not match_data["players"]:
            print("  WARNING: No player ratings found!")
            continue

        match_updates = []
        for sp in match_data["players"]:
            matched = None
            for p in players:
                if match_player_name(sp["name"], p["name"]):
                    matched = p
                    break
            if not matched:
                continue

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
            print(f"    {update['player_name']:<22} rtg:{sp['rating']:.1f}  {update['old_price']:.1f} -> {update['new_price']:.1f} ({arrow}{update['change_pct']*100:.1f}%)")

        matches_history.append({
            "url": match_data["url"],
            "home_team": match_data["home_team"],
            "away_team": match_data["away_team"],
            "home_score": match_data["home_score"],
            "away_score": match_data["away_score"],
            "opponent_tier": opponent_tier,
            "result": match_result,
            "updates": match_updates,
            "processed_at": datetime.utcnow().isoformat(),
        })
        for update in match_updates:
            price_history.append({
                "player_id": update["player_id"],
                "player_name": update["player_name"],
                "price": update["new_price"],
                "change_pct": update["change_pct"],
                "source": "match",
                "recorded_at": datetime.utcnow().isoformat(),
            })

    print("\n[3/4] Saving...")
    save_json("players.json", players)
    save_json("price_history.json", price_history)
    save_json("matches.json", matches_history)

    print("\n[4/4] Done!")
    print("\n  CURRENT PRICES:")
    for p in sorted(players, key=lambda x: x["price"], reverse=True):
        print(f"    {p['name']:<22} {p['price']:>8.2f} EWP")


if __name__ == "__main__":
    asyncio.run(run_recalc())

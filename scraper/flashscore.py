"""
esamarket FlashScore Scraper v5
"""

import asyncio
import json
from datetime import datetime
from playwright.async_api import async_playwright

FLASHSCORE_BASE = "https://www.flashscore.pl"
LEGIA_URL = FLASHSCORE_BASE + "/druzyna/legia-warszawa/K6kUepBs"


async def get_last_match_urls(page, team_url, count=2):
    await page.goto(team_url + "/wyniki/", wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)
    match_links = await page.eval_on_selector_all(
        'a[href*="/mecz/"]',
        'els => els.map(e => e.href).filter(h => h.includes("/mecz/"))'
    )
    seen = set()
    unique = []
    for link in match_links:
        clean = link.split("#")[0].split("?")[0].rstrip("/")
        if clean not in seen and "/mecz/" in clean:
            seen.add(clean)
            unique.append(clean)
            if len(unique) >= count:
                break
    return unique


async def scrape_match_ratings(page, match_url):
    # Go directly to player stats page - full URL path, not hash
    stats_url = match_url.rstrip("/") + "/szczegoly/statystyki-gracza/top/"
    print("[scraper] Loading: " + stats_url)
    await page.goto(stats_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(5000)

    # Screenshot for debug
    try:
        await page.screenshot(path="data/debug_stats.png", full_page=True)
    except Exception:
        pass

    # Extract match info
    match_info = await page.evaluate('''() => {
        const info = {};
        const home = document.querySelector('.duelParticipant__home, [class*="home"] [class*="participant"]');
        const away = document.querySelector('.duelParticipant__away, [class*="away"] [class*="participant"]');
        info.home_team = home ? home.textContent.trim() : "Unknown";
        info.away_team = away ? away.textContent.trim() : "Unknown";
        const scores = document.querySelectorAll('.detailScore__wrapper span, [class*="detailScore"] span');
        if (scores.length >= 2) {
            info.home_score = parseInt(scores[0].textContent.trim()) || 0;
            info.away_score = parseInt(scores[1].textContent.trim()) || 0;
        }
        return info;
    }''')

    # Extract player ratings
    # FlashScore shows ratings in colored badges next to player names
    # Names are abbreviated: "Boigard Q.", "Vallejo H." etc.
    players = await page.evaluate('''() => {
        const results = [];
        const ratingPattern = /^[1-9]\.[0-9]$/;

        // Find all elements that contain a rating value (X.X)
        const allSpans = document.querySelectorAll('span, div, td, a');

        for (const el of allSpans) {
            // Only leaf elements or elements with minimal children
            const text = el.textContent.trim().replace(",", ".");
            if (!ratingPattern.test(text)) continue;

            const rating = parseFloat(text);
            if (rating < 1 || rating > 10) continue;

            // Found a rating - now find the player name in the same row
            // Walk up to find the row container
            let row = el.parentElement;
            for (let i = 0; i < 8; i++) {
                if (!row) break;

                // Look for player name - usually an anchor tag or element with player name
                const anchors = row.querySelectorAll('a');
                for (const a of anchors) {
                    const name = a.textContent.trim();
                    // Player names are like "Boigard Q." or "Kapustka B."
                    if (name.length > 2 && name.length < 40 && !ratingPattern.test(name)) {
                        // Check it looks like a name (has letters, maybe a dot)
                        if (/[A-Za-z]/.test(name) && !/^\d/.test(name)) {
                            results.push({
                                name: name,
                                rating: rating,
                                goals: 0,
                                assists: 0
                            });
                            break;
                        }
                    }
                }

                // If we found a player for this rating, stop walking up
                if (results.length > 0 && results[results.length - 1].rating === rating) {
                    // Check if this is a new find (not duplicate from inner loop)
                    break;
                }

                row = row.parentElement;
            }
        }

        // Deduplicate by name (keep first occurrence = highest rated)
        const seen = new Set();
        return results.filter(p => {
            const key = p.name + "_" + p.rating;
            if (seen.has(p.name)) return false;
            seen.add(p.name);
            return true;
        });
    }''')

    if players:
        for p in players:
            print("[scraper]   RATING: " + p["name"] + " = " + str(p["rating"]))
    else:
        # Debug dump
        lines = await page.evaluate('''() => {
            return document.body.innerText.split("\\n")
                .map(l => l.trim())
                .filter(l => l.length > 3 && l.length < 100)
                .filter(l => /\\d\\.\\d/.test(l) || l.includes("Ocena"))
                .slice(0, 20);
        }''')
        print("[scraper] NO RATINGS. Debug lines:")
        for line in lines:
            print("[scraper]   > " + line)

    return {
        "url": match_url,
        "home_team": match_info.get("home_team", "Unknown"),
        "away_team": match_info.get("away_team", "Unknown"),
        "home_score": match_info.get("home_score", 0),
        "away_score": match_info.get("away_score", 0),
        "players": players,
        "scraped_at": datetime.utcnow().isoformat(),
    }


async def scrape_legia_last_matches(match_count=2):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            viewport={"width": 1280, "height": 800},
            locale="pl-PL",
        )
        page = await context.new_page()
        print("[scraper] Finding last " + str(match_count) + " Legia matches...")
        match_urls = await get_last_match_urls(page, LEGIA_URL, count=match_count)
        print("[scraper] Found " + str(len(match_urls)) + " match URLs")
        results = []
        for url in match_urls:
            print("[scraper] === SCRAPING: " + url)
            try:
                match_data = await scrape_match_ratings(page, url)
                ht = match_data["home_team"]
                hs = str(match_data["home_score"])
                aws = str(match_data["away_score"])
                at = match_data["away_team"]
                pc = str(len(match_data["players"]))
                print("[scraper]   RESULT: " + ht + " " + hs + ":" + aws + " " + at)
                print("[scraper]   PLAYERS WITH RATINGS: " + pc)
                results.append(match_data)
            except Exception as e:
                print("[scraper]   ERROR: " + str(e))
        await browser.close()
    return results


if __name__ == "__main__":
    matches = asyncio.run(scrape_legia_last_matches(2))
    print(json.dumps(matches, indent=2, ensure_ascii=False))

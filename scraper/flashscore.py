"""
esamarket FlashScore Scraper v6
"""

import asyncio
import json
from datetime import datetime
from playwright.async_api import async_playwright

FLASHSCORE_BASE = "https://www.flashscore.pl"
LEGIA_URL = FLASHSCORE_BASE + "/druzyna/legia-warszawa/K6kUepBs"

# Words that are NOT player names
BLACKLIST = ["top statystyki", "podania", "atak", "obrona", "bramkarz", "strzaly",
             "ocena", "wszystkie", "pomocnik", "napastnik", "skrzydlowy", "obronca",
             "boczny", "srodkowy", "ofensywny", "defensywny", "ogolne", "mecz",
             "kursy", "tabela", "wiadomosci", "video", "szczegoly", "statystyki",
             "sklady", "statystyki zawodnikow", "kontakty", "udane", "strzaly celne"]


def is_blacklisted(name):
    lower = name.lower()
    for b in BLACKLIST:
        if b in lower:
            return True
    return False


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
    stats_url = match_url.rstrip("/") + "/szczegoly/statystyki-gracza/top/"
    print("[scraper] Loading: " + stats_url)
    await page.goto(stats_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)

    # Scroll down to load ALL players (FlashScore lazy-loads rows)
    for i in range(5):
        await page.evaluate("window.scrollBy(0, 800)")
        await page.wait_for_timeout(500)
    # Scroll back to top
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(1000)

    try:
        await page.screenshot(path="data/debug_stats.png", full_page=True)
    except Exception:
        pass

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

    # Get page HTML structure to understand layout
    debug_html = await page.evaluate('''() => {
        // Find elements that contain rating-like numbers
        const els = document.querySelectorAll('*');
        const rows = [];
        for (const el of els) {
            const text = el.textContent.trim().replace(",", ".");
            if (/^[5-9]\\.[0-9]$/.test(text) && el.children.length === 0) {
                // Found a rating element - get its parent row HTML
                let p = el.parentElement;
                for (let i = 0; i < 5; i++) {
                    if (!p) break;
                    if (p.children.length >= 2) {
                        rows.push({
                            rating: text,
                            rowText: p.textContent.substring(0, 150).replace(/\\s+/g, " ").trim(),
                            tagName: p.tagName,
                            className: (p.className || "").substring(0, 80)
                        });
                        break;
                    }
                    p = p.parentElement;
                }
            }
        }
        return rows.slice(0, 15);
    }''')

    print("[scraper] Rating elements found: " + str(len(debug_html)))
    for row in debug_html[:5]:
        print("[scraper]   ROW: [" + row["rating"] + "] " + row["rowText"][:80])
        print("[scraper]        class=" + row["className"][:60])

    # Now extract ratings with smarter name matching
    players = await page.evaluate('''() => {
        const results = [];
        const seen = new Set();

        // Find all elements containing a rating
        const allEls = document.querySelectorAll('*');
        for (const el of allEls) {
            if (el.children.length > 0) continue;
            const text = el.textContent.trim().replace(",", ".");
            if (!/^[5-9]\\.[0-9]$/.test(text)) continue;

            const rating = parseFloat(text);

            // Walk up to find a row-like container
            let container = el.parentElement;
            for (let i = 0; i < 8; i++) {
                if (!container) break;

                // Get ALL text content of this container
                const fullText = container.textContent.replace(/\\s+/g, " ").trim();

                // Look for player name pattern: "Surname F." or "Name Surname"
                // FlashScore uses "Surname X." format with position below
                const nameMatch = fullText.match(/([A-Z\u00C0-\u017E][a-z\u00C0-\u017E]+\\s[A-Z]\\.)/) ||
                                  fullText.match(/([A-Z\u00C0-\u017E][a-z\u00C0-\u017E]{2,}\\s[A-Z\u00C0-\u017E]\\.)/);

                if (nameMatch) {
                    const name = nameMatch[1].trim();
                    if (!seen.has(name) && name.length > 3 && name.length < 30) {
                        seen.add(name);
                        results.push({name: name, rating: rating, goals: 0, assists: 0});
                        break;
                    }
                }

                // Also try: find <a> tags that link to player pages
                const links = container.querySelectorAll('a[href*="zawodnik"], a[href*="hrac"], a[href*="player"]');
                for (const link of links) {
                    const lname = link.textContent.trim();
                    if (lname.length > 3 && lname.length < 30 && !seen.has(lname) && /[A-Za-z]/.test(lname)) {
                        seen.add(lname);
                        results.push({name: lname, rating: rating, goals: 0, assists: 0});
                        break;
                    }
                }

                if (results.length > 0 && results[results.length - 1].rating === rating && seen.size > results.length - 1) break;
                container = container.parentElement;
            }
        }

        return results;
    }''')

    if players:
        for p in players:
            print("[scraper]   PLAYER: " + p["name"] + " = " + str(p["rating"]))
    else:
        print("[scraper] Still no players found.")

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
                print("[scraper]   TOTAL PLAYERS: " + pc)
                results.append(match_data)
            except Exception as e:
                print("[scraper]   ERROR: " + str(e))
        await browser.close()
    return results


if __name__ == "__main__":
    matches = asyncio.run(scrape_legia_last_matches(2))
    print(json.dumps(matches, indent=2, ensure_ascii=False))

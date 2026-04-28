"""
esamarket FlashScore Scraper v8 — with goal context
"""

import asyncio
import json
import re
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


async def scrape_goal_details(page, match_url):
    """
    Scrape match timeline from SZCZEGOLY tab.
    Returns list of goals with minute, scorer, score_after.
    Example: [{"minute": 29, "scorer": "Adamski R.", "score_after": "1:0", "home_score": 1, "away_score": 0}]
    """
    details_url = match_url.rstrip("/") + "/szczegoly/"
    print("[scraper] Loading details: " + details_url)
    await page.goto(details_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)

    goals = await page.evaluate('''() => {
        const goals = [];
        const body = document.body.innerText;
        const lines = body.split("\\n").map(l => l.trim()).filter(l => l.length > 0);

        // Track running score
        let homeScore = 0;
        let awayScore = 0;
        let foundFirstHalf = false;

        for (let i = 0; i < lines.length; i++) {
            const line = lines[i];

            // Look for score lines like "1 - 0" or "2 - 1"
            const scoreMatch = line.match(/^(\\d+)\\s*-\\s*(\\d+)$/);
            if (scoreMatch) {
                homeScore = parseInt(scoreMatch[1]);
                awayScore = parseInt(scoreMatch[2]);
                continue;
            }

            // Look for minute indicators like "3'" or "45+2'" or "90+3'"
            const minuteMatch = line.match(/^(\\d+)(?:\\+(\\d+))?'$/);
            if (minuteMatch) {
                const baseMin = parseInt(minuteMatch[1]);
                const addedMin = minuteMatch[2] ? parseInt(minuteMatch[2]) : 0;
                const minute = baseMin + addedMin;

                // Next few lines should contain score and/or player name
                // Look ahead for goal info
                for (let j = i + 1; j < Math.min(i + 5, lines.length); j++) {
                    const nextLine = lines[j];

                    // Check if this is a score change
                    const nextScore = nextLine.match(/^(\\d+)\\s*-\\s*(\\d+)$/);
                    if (nextScore) {
                        const newHome = parseInt(nextScore[1]);
                        const newAway = parseInt(nextScore[2]);

                        // Score changed = goal was scored
                        if (newHome !== homeScore || newAway !== awayScore) {
                            // Find the scorer name nearby
                            let scorer = "";
                            for (let k = j - 2; k <= j + 3; k++) {
                                if (k >= 0 && k < lines.length && k !== j) {
                                    const candidate = lines[k];
                                    // Player name pattern: "Surname X." or has letters and is short
                                    if (candidate.length > 3 && candidate.length < 35 &&
                                        /[A-Z]/.test(candidate) && !/^\\d/.test(candidate) &&
                                        !candidate.match(/^\\d+\\s*-\\s*\\d+$/) && !candidate.match(/^\\d+'$/)) {
                                        // Skip common non-name words
                                        const lower = candidate.toLowerCase();
                                        if (!lower.includes("polowa") && !lower.includes("koniec") &&
                                            !lower.includes("youtube") && !lower.includes("reklama")) {
                                            scorer = candidate.replace(/[()]/g, "").trim();
                                            break;
                                        }
                                    }
                                }
                            }

                            homeScore = newHome;
                            awayScore = newAway;

                            goals.push({
                                minute: minute,
                                scorer: scorer,
                                home_score: newHome,
                                away_score: newAway,
                                score_after: newHome + ":" + newAway,
                            });
                        }
                        break;
                    }
                }
            }
        }

        return goals;
    }''')

    print("[scraper] Goals found: " + str(len(goals)))
    for g in goals:
        print("[scraper]   " + str(g["minute"]) + "' " + g["score_after"] + " " + g["scorer"])

    return goals


async def scrape_match_ratings(page, match_url):
    # First: get goal details from SZCZEGOLY
    goal_details = await scrape_goal_details(page, match_url)

    # Then: get player ratings from STATYSTYKI GRACZA
    stats_url = match_url.rstrip("/") + "/szczegoly/statystyki-gracza/top/"
    print("[scraper] Loading ratings: " + stats_url)
    await page.goto(stats_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)

    for i in range(10):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(400)

    try:
        show_more = page.locator('text=/Pokaż więcej|Show more|Więcej|Load more/i')
        while await show_more.count() > 0:
            await show_more.first.click()
            await page.wait_for_timeout(1000)
    except Exception:
        pass

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)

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

    players = await page.evaluate('''() => {
        const results = [];
        const seen = new Set();
        const rows = document.querySelectorAll('[class*="tableBodyRow"], [class*="TableRow"], tr');
        for (const row of rows) {
            let rating = null;
            const spans = row.querySelectorAll('span, div, td');
            for (const s of spans) {
                if (s.children.length > 0) continue;
                const t = s.textContent.trim().replace(",", ".");
                if (/^[1-9]\\.[0-9]$/.test(t)) {
                    rating = parseFloat(t);
                    break;
                }
            }
            if (!rating) continue;
            let name = null;
            const links = row.querySelectorAll('a');
            for (const link of links) {
                const n = link.textContent.trim();
                if (n.length > 3 && n.length < 35 && /[A-Za-z]/.test(n) && !/^[0-9]/.test(n)) {
                    name = n;
                    break;
                }
            }
            if (!name) {
                const rowText = row.textContent || "";
                const m = rowText.match(/([A-Z\u00C0-\u017E][a-z\u00C0-\u017E]+\s[A-Z]\.)/);
                if (m) name = m[1];
            }
            if (name && !seen.has(name)) {
                seen.add(name);
                results.push({name: name, rating: rating, goals: 0, assists: 0});
            }
        }
        return results;
    }''')

    if players:
        for p in players:
            print("[scraper]   PLAYER: " + p["name"] + " = " + str(p["rating"]))

    return {
        "url": match_url,
        "home_team": match_info.get("home_team", "Unknown"),
        "away_team": match_info.get("away_team", "Unknown"),
        "home_score": match_info.get("home_score", 0),
        "away_score": match_info.get("away_score", 0),
        "players": players,
        "goal_details": goal_details,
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
                gc = str(len(match_data["goal_details"]))
                print("[scraper]   RESULT: " + ht + " " + hs + ":" + aws + " " + at)
                print("[scraper]   PLAYERS: " + pc + " | GOALS WITH CONTEXT: " + gc)
                results.append(match_data)
            except Exception as e:
                print("[scraper]   ERROR: " + str(e))
        await browser.close()
    return results


if __name__ == "__main__":
    matches = asyncio.run(scrape_legia_last_matches(2))
    print(json.dumps(matches, indent=2, ensure_ascii=False))

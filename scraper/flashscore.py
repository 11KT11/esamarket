"""
esamarket FlashScore Scraper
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

    # Take debug screenshot of results page
    try:
        await page.screenshot(path="data/debug_results_page.png", full_page=False)
    except Exception:
        pass

    # FlashScore uses /mecz/pilka-nozna/ URL pattern
    match_links = await page.eval_on_selector_all(
        'a[href*="/mecz/"]',
        'els => els.map(e => e.href).filter(h => h.includes("/mecz/"))'
    )

    # If that didnt work, try broader selector
    if not match_links:
        match_links = await page.eval_on_selector_all(
            'a[href*="legia-warszawa"]',
            'els => els.map(e => e.href).filter(h => h.includes("/mecz/") || h.includes("pilka-nozna"))'
        )

    # If still nothing, grab ALL links and filter
    if not match_links:
        match_links = await page.eval_on_selector_all(
            'a',
            'els => els.map(e => e.href).filter(h => h && (h.includes("/mecz/") || h.includes("K6kUepBs")))'
        )

    print("[scraper] Raw links found: " + str(len(match_links)))
    for link in match_links[:5]:
        print("[scraper]   " + link)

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
    # Try player ratings tab
    ratings_url = match_url + "/#/zestawienie-graczy"
    await page.goto(ratings_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(4000)

    # Try clicking ratings tab
    try:
        tab = page.locator('a:has-text("Oceny graczy"), button:has-text("Oceny"), a:has-text("Player")')
        if await tab.count() > 0:
            await tab.first.click()
            await page.wait_for_timeout(2000)
    except Exception:
        pass

    # Debug screenshot
    try:
        await page.screenshot(path="data/debug_match_page.png", full_page=False)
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

    players = await page.evaluate('''() => {
        const results = [];
        // Try multiple selector strategies
        const selectors = [
            '[class*="lineupRow"]',
            '[class*="playerRating"]',
            '[class*="smh__participantRow"]',
            '[class*="lineup__row"]',
            '[class*="lf__side"] [class*="lf__cell"]',
        ];
        let rows = [];
        for (const sel of selectors) {
            rows = document.querySelectorAll(sel);
            if (rows.length > 0) break;
        }
        for (const row of rows) {
            const nameEl = row.querySelector(
                '[class*="playerName"], [class*="name"], a[class*="participant"]'
            );
            const ratingEl = row.querySelector(
                '[class*="rating"], [class*="Rating"]'
            );
            if (nameEl && ratingEl) {
                const name = nameEl.textContent.trim();
                const ratingText = ratingEl.textContent.trim().replace(",", ".");
                const rating = parseFloat(ratingText);
                if (name && !isNaN(rating) && rating >= 1 && rating <= 10) {
                    let goals = 0, assists = 0;
                    results.push({name, rating, goals, assists});
                }
            }
        }
        // Log page structure for debugging
        if (results.length === 0) {
            const bodyText = document.body.innerText.substring(0, 2000);
            console.log("PAGE TEXT: " + bodyText);
        }
        return results;
    }''')

    # If no players found, log page content for debugging
    if not players:
        page_text = await page.evaluate('() => document.body.innerText.substring(0, 1500)')
        print("[scraper] PAGE CONTENT SAMPLE: " + page_text[:500])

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
            print("[scraper] Scraping: " + url)
            try:
                match_data = await scrape_match_ratings(page, url)
                ht = match_data["home_team"]
                hs = str(match_data["home_score"])
                aws = str(match_data["away_score"])
                at = match_data["away_team"]
                pc = str(len(match_data["players"]))
                print("[scraper]   " + ht + " " + hs + ":" + aws + " " + at)
                print("[scraper]   Found " + pc + " player ratings")
                results.append(match_data)
            except Exception as e:
                print("[scraper]   ERROR: " + str(e))
        await browser.close()
    return results


if __name__ == "__main__":
    matches = asyncio.run(scrape_legia_last_matches(2))
    print(json.dumps(matches, indent=2, ensure_ascii=False))

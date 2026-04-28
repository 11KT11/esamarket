"""
esamarket FlashScore Scraper v9 — fixed goal detection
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


async def scrape_goal_details(page, match_url):
    details_url = match_url.rstrip("/") + "/szczegoly/"
    print("[scraper] Loading details: " + details_url)
    await page.goto(details_url, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(3000)

    # First: dump event structure for debugging
    event_debug = await page.evaluate('''() => {
        const events = [];
        // FlashScore uses specific classes for match events
        // Look for all event containers
        const containers = document.querySelectorAll(
            '[class*="incident"], [class*="event"], [class*="smh__incident"], ' +
            '[class*="sportName"], [class*="detailMS"]'
        );
        
        // Also check for rows in the match summary section
        const allRows = document.querySelectorAll('[class*="smh__"], [class*="soccer__"], [class*="wcl__"]');
        
        for (const row of allRows) {
            const cls = (row.className || "").toString();
            const text = row.textContent.trim().substring(0, 120).replace(/\\s+/g, " ");
            // Only log rows that contain a minute indicator (number followed by ')
            if (/\\d+'/.test(text) && text.length < 120 && text.length > 3) {
                events.push({
                    class: cls.substring(0, 80),
                    text: text,
                    html: row.innerHTML.substring(0, 200)
                });
            }
        }
        return events.slice(0, 30);
    }''')

    print("[scraper] Event rows found: " + str(len(event_debug)))
    for ev in event_debug[:10]:
        print("[scraper]   CLASS: " + ev["class"][:60])
        print("[scraper]   TEXT:  " + ev["text"][:100])
        print("[scraper]   ---")

    # Extract goals using DOM-based approach
    goals = await page.evaluate('''() => {
        const goals = [];
        
        // Strategy 1: Find elements with goal-related classes
        // FlashScore marks goals with soccer ball SVGs or specific class names
        const allElements = document.querySelectorAll('*');
        
        for (const el of allElements) {
            const cls = (el.className || "").toString().toLowerCase();
            const svg = el.querySelector('svg');
            const svgUse = el.querySelector('use');
            
            // Check if this element or its children contain a goal indicator
            const isGoal = cls.includes('goal') || 
                           cls.includes('soccer-ball') ||
                           cls.includes('footballGoal') ||
                           (svgUse && (svgUse.getAttribute('href') || '').includes('goal')) ||
                           (svgUse && (svgUse.getAttribute('xlink:href') || '').includes('goal'));
            
            if (!isGoal) continue;
            
            // Found a goal element - walk up to find the event row
            let container = el;
            for (let i = 0; i < 8; i++) {
                if (!container.parentElement) break;
                container = container.parentElement;
                const text = container.textContent.trim();
                
                // Look for minute + score + name pattern
                const minuteMatch = text.match(/(\\d+)(?:\\+(\\d+))?'/);
                const scoreMatch = text.match(/(\\d+)\\s*-\\s*(\\d+)/);
                
                if (minuteMatch && scoreMatch) {
                    const minute = parseInt(minuteMatch[1]) + (minuteMatch[2] ? parseInt(minuteMatch[2]) : 0);
                    const homeScore = parseInt(scoreMatch[1]);
                    const awayScore = parseInt(scoreMatch[2]);
                    
                    // Find player name - look for links or text nodes
                    let scorer = "";
                    const links = container.querySelectorAll('a');
                    for (const link of links) {
                        const name = link.textContent.trim();
                        if (name.length > 2 && name.length < 35 && /[A-Za-z]/.test(name)) {
                            scorer = name;
                            break;
                        }
                    }
                    
                    // Avoid duplicates
                    const key = minute + ":" + homeScore + "-" + awayScore;
                    const exists = goals.some(g => (g.minute + ":" + g.home_score + "-" + g.away_score) === key);
                    
                    if (!exists) {
                        goals.push({
                            minute: minute,
                            scorer: scorer,
                            home_score: homeScore,
                            away_score: awayScore,
                            score_after: homeScore + ":" + awayScore,
                        });
                    }
                    break;
                }
            }
        }
        
        // Strategy 2: If no goals found via classes, try text-based with score changes
        if (goals.length === 0) {
            const body = document.body.innerText;
            const lines = body.split("\\n").map(l => l.trim()).filter(l => l.length > 0);
            
            let prevHome = 0;
            let prevAway = 0;
            let lastMinute = 0;
            let lastName = "";
            
            for (let i = 0; i < lines.length; i++) {
                const line = lines[i];
                
                // Minute pattern
                const minMatch = line.match(/^(\\d+)(?:\\+(\\d+))?'$/);
                if (minMatch) {
                    lastMinute = parseInt(minMatch[1]) + (minMatch[2] ? parseInt(minMatch[2]) : 0);
                    continue;
                }
                
                // Score pattern - only if it changed from previous
                const scoreMatch = line.match(/^(\\d+)\\s*-\\s*(\\d+)$/);
                if (scoreMatch && lastMinute > 0) {
                    const h = parseInt(scoreMatch[1]);
                    const a = parseInt(scoreMatch[2]);
                    
                    // Score changed = goal
                    if ((h > prevHome || a > prevAway) && (h !== prevHome || a !== prevAway)) {
                        // Look backwards for player name (within 3 lines)
                        let scorer = "";
                        for (let j = i - 1; j >= Math.max(0, i - 3); j--) {
                            const candidate = lines[j];
                            if (candidate.length > 2 && candidate.length < 35 && 
                                /[A-Za-z]/.test(candidate) && !/^\\d/.test(candidate) &&
                                !candidate.match(/^\\d+\\s*-\\s*\\d+$/) && 
                                !candidate.match(/^\\d+(?:\\+\\d+)?'$/) &&
                                !candidate.match(/^\\d+\\.$/)) {
                                const lower = candidate.toLowerCase();
                                if (!lower.includes("polowa") && !lower.includes("koniec") && 
                                    !lower.includes("youtube") && !lower.includes("reklama") &&
                                    !lower.includes("statyst")) {
                                    scorer = candidate.replace(/[()]/g, "").trim();
                                    break;
                                }
                            }
                        }
                        
                        // Also look forward
                        if (!scorer) {
                            for (let j = i + 1; j <= Math.min(lines.length - 1, i + 3); j++) {
                                const candidate = lines[j];
                                if (candidate.length > 2 && candidate.length < 35 && 
                                    /[A-Za-z]/.test(candidate) && !/^\\d/.test(candidate) &&
                                    !candidate.match(/^\\d+\\s*-\\s*\\d+$/) &&
                                    !candidate.match(/^\\d+(?:\\+\\d+)?'$/)) {
                                    scorer = candidate.replace(/[()]/g, "").trim();
                                    break;
                                }
                            }
                        }
                        
                        goals.push({
                            minute: lastMinute,
                            scorer: scorer,
                            home_score: h,
                            away_score: a,
                            score_after: h + ":" + a,
                        });
                        
                        prevHome = h;
                        prevAway = a;
                    } else {
                        prevHome = h;
                        prevAway = a;
                    }
                }
            }
        }
        
        // Sort by minute
        goals.sort((a, b) => a.minute - b.minute);
        return goals;
    }''')

    print("[scraper] Goals found: " + str(len(goals)))
    for g in goals:
        print("[scraper]   " + str(g["minute"]) + "' " + g["score_after"] + " " + g["scorer"])

    return goals


async def scrape_match_ratings(page, match_url):
    goal_details = await scrape_goal_details(page, match_url)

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
                print("[scraper]   PLAYERS: " + pc + " | GOALS: " + gc)
                results.append(match_data)
            except Exception as e:
                print("[scraper]   ERROR: " + str(e))
        await browser.close()
    return results


if __name__ == "__main__":
    matches = asyncio.run(scrape_legia_last_matches(2))
    print(json.dumps(matches, indent=2, ensure_ascii=False))

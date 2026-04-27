"""
esamarket Price Engine
Zero dependencies. Pure algorithm.
"""

SENSITIVITY = 0.05
MAX_MATCH_CHANGE = 0.15
MIN_PRICE = 10.0
DAMPENING_GAMES = 10
AVG_LEAGUE_SCORE = 0.65

TIER_MULT = {"S": 1.00, "A": 0.85, "B": 0.65, "C": 0.45, "D": 0.30}
OPP_MULT = {"S": 1.30, "A": 1.10, "B": 1.00, "C": 0.90, "D": 0.80}
COMP_MULT = {"ekstraklasa": 1.0, "puchar_polski": 0.8, "conference_league": 1.2, "europa_league": 1.4}


def calc_context_score(api_rating, opponent_tier, competition="ekstraklasa",
                       is_derby=False, is_decisive_goal=False, is_extra_time_goal=False):
    """
    Takes FlashScore rating + our context = enriched score.
    Returns (score, breakdown_dict)
    """
    score = api_rating
    breakdown = {}

    om = OPP_MULT.get(opponent_tier, 1.0)
    score *= om
    breakdown["opponent"] = f"Tier {opponent_tier} (x{om})"

    cm = COMP_MULT.get(competition, 1.0)
    score *= cm
    if cm != 1.0:
        breakdown["competition"] = f"{competition} (x{cm})"

    if is_derby:
        score *= 1.15
        breakdown["derby"] = "x1.15"

    if is_decisive_goal:
        score += 1.5
        breakdown["decisive_goal"] = "+1.5"

    if is_extra_time_goal:
        score += 2.0
        breakdown["extra_time_goal"] = "+2.0"

    return score, breakdown


def calc_alpha(api_rating, context_score, club_tier):
    """
    Alpha = how much player EXCEEDED or DISAPPOINTED expectations.
    Same 7.8 from Termalica (D) = alpha +3.0
    Same 7.8 from Legia (A) = alpha +0.4
    """
    api_norm = api_rating / 10.0
    ctx_norm = context_score / 10.0
    final = (api_norm * 0.5) + (ctx_norm * 0.5)

    tier_m = TIER_MULT.get(club_tier, 0.65)
    expected = tier_m * AVG_LEAGUE_SCORE

    if expected <= 0:
        return final, expected, 0.0

    alpha = (final - expected) / expected
    return final, expected, alpha


def calc_new_price(current_price, alpha, games_played):
    """Alpha -> new price. Clamped to +/- 15%."""
    dampening = min(1.0, DAMPENING_GAMES / max(1, games_played))
    change_pct = alpha * SENSITIVITY * dampening
    change_pct = max(-MAX_MATCH_CHANGE, min(MAX_MATCH_CHANGE, change_pct))

    new_price = current_price * (1 + change_pct)
    new_price = max(MIN_PRICE, round(new_price, 2))

    return new_price, round(change_pct, 6)


def process_player(player, rating, opponent_tier, competition="ekstraklasa",
                   is_derby=False, is_decisive_goal=False, is_extra_time_goal=False):
    """
    MAIN FUNCTION. Call once per player per match.
    
    player: dict from players.json
    rating: float, FlashScore rating 1-10
    opponent_tier: str, "S"/"A"/"B"/"C"/"D"
    
    Returns dict with all price update info.
    """
    ctx_score, breakdown = calc_context_score(
        rating, opponent_tier, competition,
        is_derby, is_decisive_goal, is_extra_time_goal
    )

    club_tier = TIER_MULT.get("A", 0.85)  # Legia = Tier A for MVP
    # When we expand to other clubs, read tier from clubs.json
    final, expected, alpha = calc_alpha(rating, ctx_score, "A")

    new_price, change_pct = calc_new_price(
        player["price"], alpha, player["games"]
    )

    return {
        "player_id": player["id"],
        "player_name": player["name"],
        "old_price": player["price"],
        "new_price": new_price,
        "change_pct": change_pct,
        "api_rating": rating,
        "context_score": round(ctx_score, 2),
        "final_score": round(final, 4),
        "expected": round(expected, 4),
        "alpha": round(alpha, 4),
        "breakdown": breakdown,
    }

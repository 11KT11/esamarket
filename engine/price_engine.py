SENSITIVITY = 0.05
MAX_MATCH_CHANGE = 0.15
MIN_PRICE = 10.0
DAMPENING_GAMES = 10
AVG_LEAGUE_SCORE = 0.65

TIER_MULT = {"S": 1.00, "A": 0.85, "B": 0.65, "C": 0.45, "D": 0.30}
OPP_EXPECT = {"S": 1.15, "A": 1.05, "B": 1.00, "C": 0.90, "D": 0.80}
COMP_EXPECT = {"ekstraklasa": 1.0, "puchar_polski": 0.85, "conference_league": 1.1, "europa_league": 1.2}

DECISIVE_GOAL_BONUS = 1.5
EXTRA_TIME_GOAL_BONUS = 2.0

# Derby tiers: (expectations multiplier, change amplifier)
DERBY_TIERS = {
    "wielkie_derby": (1.25, 1.40),  # Legia vs Lech
    "derby":         (1.15, 1.25),  # Legia vs Widzew, Rakow
    "rywalizacja":   (1.05, 1.10),  # Legia vs Gornik
    "none":          (1.00, 1.00),  # normal match
}


def calc_context_score(api_rating, is_decisive_goal=False, is_extra_time_goal=False):
    score = api_rating
    breakdown = {}
    if is_decisive_goal:
        score += DECISIVE_GOAL_BONUS
        breakdown["decisive_goal"] = "+" + str(DECISIVE_GOAL_BONUS)
    if is_extra_time_goal:
        score += EXTRA_TIME_GOAL_BONUS
        breakdown["extra_time_goal"] = "+" + str(EXTRA_TIME_GOAL_BONUS)
    return score, breakdown


def calc_expected(club_tier, opponent_tier, competition="ekstraklasa", derby_tier="none"):
    base = TIER_MULT.get(club_tier, 0.65) * AVG_LEAGUE_SCORE
    opp = OPP_EXPECT.get(opponent_tier, 1.0)
    comp = COMP_EXPECT.get(competition, 1.0)
    derby_expect, _ = DERBY_TIERS.get(derby_tier, (1.0, 1.0))

    expected = base * opp * comp * derby_expect
    breakdown = {
        "club_tier": club_tier,
        "opponent_tier": opponent_tier + " (x" + str(opp) + ")",
        "competition": competition + " (x" + str(comp) + ")",
    }
    if derby_tier != "none":
        breakdown["derby_expectations"] = derby_tier + " (x" + str(derby_expect) + ")"
    return expected, breakdown


def calc_alpha(final_score, expected):
    if expected <= 0:
        return 0.0
    return (final_score - expected) / expected


def calc_new_price(current_price, alpha, games_played, derby_tier="none"):
    dampening = min(1.0, DAMPENING_GAMES / max(1, games_played))
    change_pct = alpha * SENSITIVITY * dampening

    _, derby_amp = DERBY_TIERS.get(derby_tier, (1.0, 1.0))
    change_pct *= derby_amp

    change_pct = max(-MAX_MATCH_CHANGE, min(MAX_MATCH_CHANGE, change_pct))
    new_price = current_price * (1 + change_pct)
    new_price = max(MIN_PRICE, round(new_price, 2))
    return new_price, round(change_pct, 6)


def process_player(player, rating, opponent_tier, competition="ekstraklasa",
                   derby_tier="none", is_decisive_goal=False, is_extra_time_goal=False):
    ctx_score, ctx_breakdown = calc_context_score(rating, is_decisive_goal, is_extra_time_goal)

    api_norm = rating / 10.0
    ctx_norm = ctx_score / 10.0
    final_score = (api_norm * 0.5) + (ctx_norm * 0.5)

    expected, exp_breakdown = calc_expected("A", opponent_tier, competition, derby_tier)
    alpha = calc_alpha(final_score, expected)
    new_price, change_pct = calc_new_price(player["price"], alpha, player["games"], derby_tier)

    breakdown = {}
    breakdown.update(ctx_breakdown)
    breakdown.update(exp_breakdown)
    if derby_tier != "none":
        _, amp = DERBY_TIERS.get(derby_tier, (1.0, 1.0))
        breakdown["derby_amplifier"] = derby_tier + " (x" + str(amp) + " on change)"

    return {
        "player_id": player["id"],
        "player_name": player["name"],
        "old_price": player["price"],
        "new_price": new_price,
        "change_pct": change_pct,
        "api_rating": rating,
        "context_score": round(ctx_score, 2),
        "final_score": round(final_score, 4),
        "expected": round(expected, 4),
        "alpha": round(alpha, 4),
        "breakdown": breakdown,
    }

SENSITIVITY = 0.05
MAX_MATCH_CHANGE = 0.15
MIN_PRICE = 10.0
DAMPENING_GAMES = 10
AVG_LEAGUE_SCORE = 0.65

TIER_MULT = {"S": 1.00, "A": 0.85, "B": 0.65, "C": 0.45, "D": 0.30}
OPP_EXPECT = {"S": 1.15, "A": 1.05, "B": 1.00, "C": 0.90, "D": 0.80}
COMP_EXPECT = {"ekstraklasa": 1.0, "puchar_polski": 0.85, "conference_league": 1.1, "europa_league": 1.2}

DERBY_TIERS = {
    "wielkie_derby": (1.25, 1.40),
    "derby":         (1.15, 1.25),
    "rywalizacja":   (1.05, 1.10),
    "none":          (1.00, 1.00),
}


def calc_goal_bonus(goal_context):
    if not goal_context:
        return 0.0, {}
    minute = goal_context.get("minute", 45)
    sb_h = goal_context.get("score_before_home", 0)
    sb_a = goal_context.get("score_before_away", 0)
    sa_h = goal_context.get("score_after_home", 0)
    sa_a = goal_context.get("score_after_away", 0)
    f_h = goal_context.get("final_home", 0)
    f_a = goal_context.get("final_away", 0)
    is_home = goal_context.get("legia_is_home", True)
    xg = goal_context.get("xg", None)
    breakdown = {}
    bonus = 1.0
    if is_home:
        legia_before = sb_h
        opp_before = sb_a
        legia_after = sa_h
        legia_final = f_h
        opp_final = f_a
    else:
        legia_before = sb_a
        opp_before = sb_h
        legia_after = sa_a
        legia_final = f_a
        opp_final = f_h
    diff_before = legia_before - opp_before
    if diff_before < 0 and (legia_after - opp_before) == 0:
        bonus += 1.5
        breakdown["equalizer"] = "+1.5"
    elif diff_before < 0 and (legia_after - opp_before) < 0:
        bonus += 0.2
        breakdown["consolation"] = "+0.2"
    elif diff_before == 0 and (legia_after - opp_before) > 0:
        bonus += 2.0
        breakdown["go_ahead"] = "+2.0"
    elif diff_before > 0 and (legia_after - opp_before) > 1:
        bonus += 0.5
        breakdown["insurance"] = "+0.5"
    elif diff_before > 0:
        bonus += 0.8
        breakdown["extending_lead"] = "+0.8"
    if legia_final > opp_final and (legia_final - opp_final) == 1:
        if diff_before <= 0 and (legia_after - opp_before) > 0:
            bonus += 1.0
            breakdown["match_winner"] = "+1.0"
    if minute >= 90:
        bonus *= 1.8
        breakdown["90+_minute"] = "x1.8"
    elif minute >= 85:
        bonus *= 1.4
        breakdown["85+_minute"] = "x1.4"
    elif minute >= 75:
        bonus *= 1.1
        breakdown["75+_minute"] = "x1.1"
    elif minute <= 5:
        bonus *= 1.2
        breakdown["early_goal"] = "x1.2"
    if xg is not None and xg >= 0:
        xg_bonus = round((1.0 - xg) * 0.5, 2)
        if xg_bonus > 0:
            bonus += xg_bonus
            breakdown["xg_difficulty"] = "xG " + str(xg) + " (+" + str(xg_bonus) + ")"
    return round(bonus, 2), breakdown


def calc_context_score(api_rating, goal_bonuses=None):
    score = api_rating
    breakdown = {}
    if goal_bonuses:
        total_goal_bonus = 0
        for i, gb in enumerate(goal_bonuses):
            bonus_val, bonus_breakdown = gb
            total_goal_bonus += bonus_val
            for k, v in bonus_breakdown.items():
                breakdown["goal" + str(i+1) + "_" + k] = v
        if total_goal_bonus > 0:
            score += total_goal_bonus
            breakdown["total_goal_bonus"] = "+" + str(round(total_goal_bonus, 2))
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
                   derby_tier="none", goal_bonuses=None):
    ctx_score, ctx_breakdown = calc_context_score(rating, goal_bonuses)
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


def min_max_normalize(values, low=0.0, high=100.0):
    if not values:
        return []

    vmin = min(values)
    vmax = max(values)

    if vmax == vmin:
        return [50.0] * len(values)

    scale = (high - low) / (vmax - vmin)
    return [round(low + (v - vmin) * scale, 2) for v in values]



def get_tier(score):
    if score >= 60.0:
        return "High"
    if score >= 30.0:
        return "Moderate"
    return "Low"


def calculate_district_risk_scores(districts_df):
    df = districts_df.copy()

    df['dfsi_score'] = df['dfsi_score'].fillna(df['dfsi_score'].median())
    df['corrected_flooded_area'] = df['corrected_flooded_area'].fillna(0.0)
    df['mean_flood_duration_days'] = df['mean_flood_duration_days'].fillna(
        df['mean_flood_duration_days'].median()
    )

    pop = df['population'].apply(lambda p: max(p, 1000) if p and p > 0 else 100000)
    casualty_rate = (df['human_fatality_total'] + 0.5 * df['human_injured_total']) / pop * 100000

    dfsi = min_max_normalize(df['dfsi_score'].tolist())
    area = min_max_normalize(df['corrected_flooded_area'].tolist())
    cas = min_max_normalize(casualty_rate.tolist())
    dur = min_max_normalize(df['mean_flood_duration_days'].tolist())

    scores = [
        round(0.35 * d + 0.30 * a + 0.20 * c + 0.15 * t, 2)
        for d, a, c, t in zip(dfsi, area, cas, dur)
    ]

    df['risk_score'] = scores
    df['risk_tier'] = [get_tier(s) for s in scores]
    return df


URGENCY_POINTS = {"Critical": 40.0, "High": 30.0, "Medium": 20.0, "Low": 10.0}
TIER_POINTS = {"High": 30.0, "Moderate": 15.0, "Low": 5.0}



def calculate_request_priority_score(urgency_level, district_risk_tier, quantity_requested, available_quantity):
    urgency = URGENCY_POINTS.get(urgency_level, 10.0)
    tier = TIER_POINTS.get(district_risk_tier, 5.0)

    if quantity_requested <= 0:
        feasibility = 5.0
    elif available_quantity <= 0:
        feasibility = 5.0
    elif available_quantity >= quantity_requested:
        feasibility = 30.0
    else:
        feasibility = round(
            30.0 * available_quantity / quantity_requested, 2
        )

    return min(100.0, round(urgency + tier + feasibility, 2))


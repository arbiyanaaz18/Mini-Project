import os

import pandas as pd

from algorithms import calculate_district_risk_scores
from database import create_schema, get_db_connection

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLEANED_DATA_DIR = os.path.join(PROJECT_ROOT, "cleaned_data")

AMBIGUOUS_DISTRICT_STATES = {
    114: "BIHAR",
    401: "MAHARASHTRA",
    138: "CHHATTISGARH",
    656: "UTTAR PRADESH",
    140: "CHHATTISGARH",
    402: "MAHARASHTRA",
    141: "CHHATTISGARH",
    222: "HIMACHAL PRADESH",
    221: "HIMACHAL PRADESH",
    657: "UTTAR PRADESH",
    538: "RAJASTHAN",
    658: "UTTAR PRADESH",
}

DEMO_RESOURCES = [
    ("Packaged Drinking Water (20L Cans)", "Food & Water", "Cans", 15000, 15000, 0, "Central Warehouse Nagpur", "Available", 1),
    ("Ready-to-Eat Meal Ration Kits", "Food & Water", "Kits", 25000, 25000, 0, "Regional Hub Kolkata", "Available", 1),
    ("Emergency Medical Trauma Kits", "Medical Supplies", "Kits", 5000, 5000, 0, "Red Cross Hub Delhi", "Available", 1),
    ("Inflatable Rescue Motorboats", "Rescue Equipment", "Boats", 250, 250, 0, "NDRF Base Pune", "Available", 1),
    ("Family Relief Tarpaulin Tents", "Shelter", "Tents", 8000, 8000, 0, "Disaster Depot Guwahati", "Available", 1),
    ("Portable Diesel Generators (5kVA)", "Power & Utility", "Units", 400, 400, 0, "South Hub Chennai", "Available", 1),
    ("High-Capacity Water Purification Units", "Food & Water", "Units", 120, 120, 0, "Central Warehouse Nagpur", "Available", 1),
    ("Chlorine Disinfection Tablets (Bottles)", "Medical Supplies", "Bottles", 50000, 50000, 0, "National Depot Hyderabad", "Available", 1),
]


def text_or_none(value, strip=False):
    if pd.isna(value):
        return None
    text = str(value)
    return text.strip() if strip else text


def resolve_district_states(df_impact, df_dfsi):
    state_mapping = df_dfsi.groupby(df_dfsi["Unnamed: 0"].str.strip())["State_Name"].unique().to_dict()
    single_state = {
        name: states[0].strip().upper()
        for name, states in state_mapping.items()
        if len(states) == 1
    }

    assigned = []
    for idx, row in df_impact.iterrows():
        name = row["Dist_Name"].strip()
        if idx in AMBIGUOUS_DISTRICT_STATES:
            assigned.append(AMBIGUOUS_DISTRICT_STATES[idx])
        elif name in single_state:
            assigned.append(single_state[name])
        else:
            assigned.append(state_mapping.get(name, ["UNKNOWN"])[0].strip().upper())
    return assigned


def seed_database(db_path=None):
    print("\n" + "=" * 65)
    print("Starting database initialization and dataset ingestion")
    print("=" * 65)

    conn = get_db_connection(db_path)

    print("[1/6] Creating database tables and indexes...")
    create_schema(conn)
    cursor = conn.cursor()

    for table in (
        "resource_requests",
        "reported_incidents",
        "resources",
        "annual_impact",
        "flood_events",
        "districts",
        "states",
    ):
        cursor.execute(f"DELETE FROM {table};")
    conn.commit()

    print("[2/6] Ingesting districts, states and vulnerability data...")
    df_dfsi = pd.read_csv(os.path.join(CLEANED_DATA_DIR, "cleaned_DFSI.csv"))
    df_impact = pd.read_csv(os.path.join(CLEANED_DATA_DIR, "cleaned_District_FloodImpact (1).csv"))
    df_area = pd.read_csv(os.path.join(CLEANED_DATA_DIR, "cleaned_District_FloodedArea (1).csv"))

    df_dfsi["Unnamed: 0"] = df_dfsi["Unnamed: 0"].str.strip()
    df_dfsi["State_Name"] = df_dfsi["State_Name"].str.strip().str.upper()
    df_impact["Dist_Name"] = df_impact["Dist_Name"].str.strip()
    df_area["Dist_Name"] = df_area["Dist_Name"].str.strip()

    dfsi_grouped = df_dfsi.groupby(["Unnamed: 0", "State_Name"])["DFSI"].mean().to_dict()

    assigned_states = resolve_district_states(df_impact, df_dfsi)
    df_impact["State_Name"] = assigned_states

    unique_states = sorted(set(assigned_states))
    for state in unique_states:
        cursor.execute("INSERT OR IGNORE INTO states (state_name) VALUES (?);", (state,))
    conn.commit()

    cursor.execute("SELECT state_id, state_name FROM states;")
    state_ids = {row["state_name"]: row["state_id"] for row in cursor.fetchall()}

    districts = pd.DataFrame({
        "district_name": df_impact["Dist_Name"],
        "state_name": df_impact["State_Name"],
        "population": df_impact["Population"].fillna(0).astype(int),
        "human_fatality_total": df_impact["Human_fatality"].fillna(0).astype(int),
        "human_injured_total": df_impact["Human_injured"].fillna(0).astype(int),
        "mean_flood_duration_days": df_impact["Mean_Flood_Duration"].fillna(
            df_impact["Mean_Flood_Duration"].median()
        ),
        "percent_flooded_area": df_area["Percent_Flooded_Area"].fillna(0.0),
        "permanent_water_percent": df_area["Parmanent_Water"].fillna(0.0),
        "corrected_flooded_area": df_area["Corrected_Percent_Flooded_Area"].fillna(0.0),
    })

    dfsi_scores = []
    for _, row in districts.iterrows():
        score = dfsi_grouped.get((row["district_name"], row["state_name"]))
        if score is None or pd.isna(score):
            fallback = df_dfsi[df_dfsi["Unnamed: 0"] == row["district_name"]]["DFSI"]
            score = fallback.mean() if not fallback.empty else 10.0
        dfsi_scores.append(round(float(score), 4))
    districts["dfsi_score"] = dfsi_scores

    scored = calculate_district_risk_scores(districts)

    district_rows = [
        (
            r["district_name"],
            state_ids[r["state_name"]],
            float(r["dfsi_score"]),
            int(r["population"]),
            int(r["human_fatality_total"]),
            int(r["human_injured_total"]),
            float(r["mean_flood_duration_days"]),
            float(r["percent_flooded_area"]),
            float(r["permanent_water_percent"]),
            float(r["corrected_flooded_area"]),
            float(r["risk_score"]),
            str(r["risk_tier"]),
        )
        for _, r in scored.iterrows()
    ]

    cursor.executemany("""
        INSERT INTO districts (
            district_name, state_id, dfsi_score, population, human_fatality_total,
            human_injured_total, mean_flood_duration_days, percent_flooded_area,
            permanent_water_percent, corrected_flooded_area, risk_score, risk_tier
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    """, district_rows)
    conn.commit()
    print(f"   Inserted {len(unique_states)} states and {len(district_rows)} districts.")

    print("[3/6] Ingesting historical flood events...")
    df_events = pd.read_csv(os.path.join(CLEANED_DATA_DIR, "cleaned_India_Flood_Inventory_v3 (1).csv"))

    event_rows = []
    for _, r in df_events.iterrows():
        event_rows.append((
            str(r["UEI"]).strip(),
            text_or_none(r["Start Date"]),
            text_or_none(r["End Date"]),
            float(r["Duration(Days)"]) if pd.notna(r["Duration(Days)"]) else 0.0,
            text_or_none(r["Main Cause"], strip=True) or "Unspecified",
            text_or_none(r["State"], strip=True) or "India",
            text_or_none(r["Districts"], strip=True),
            int(r["Human fatality"]) if pd.notna(r["Human fatality"]) else 0,
            int(r["Human injured"]) if pd.notna(r["Human injured"]) else 0,
            text_or_none(r["Human Displaced"]),
            text_or_none(r["Animal Fatality"]),
            text_or_none(r["Description of Casualties/injured"]),
            text_or_none(r["Extent of damage"]),
            text_or_none(r["Event Source"], strip=True) or "IMD",
            text_or_none(r["District_LGD_Codes"]),
            text_or_none(r["State_Codes"]),
        ))

    cursor.executemany("""
        INSERT INTO flood_events (
            uei, start_date, end_date, duration_days, main_cause, state_name,
            districts_mentioned, human_fatality, human_injured, human_displaced,
            animal_fatality, description, extent_of_damage, event_source,
            district_lgd_codes, state_codes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    """, event_rows)
    conn.commit()
    print(f"   Inserted {len(event_rows)} flood events.")

    print("[4/6] Ingesting annual disaster trends...")
    df_annual = pd.read_csv(os.path.join(CLEANED_DATA_DIR, "cleaned_disaster_dataset_1.csv"))

    annual_rows = [
        (
            str(r["Year"]).strip(),
            int(r["Lives Lost (in Nos.)"]),
            int(r["Cattle Lost (in Nos.)"]),
            int(r["House damaged (in Nos.)"]),
            float(r["Cropped areas affected (in lakh ha)"]),
        )
        for _, r in df_annual.iterrows()
    ]

    cursor.executemany("""
        INSERT INTO annual_impact (
            year, lives_lost, cattle_lost, houses_damaged, cropped_area_affected_lakh_ha
        ) VALUES (?, ?, ?, ?, ?);
    """, annual_rows)
    conn.commit()
    print(f"   Inserted {len(annual_rows)} annual impact records.")

    print("[5/6] Seeding demo relief resources...")
    cursor.executemany("""
        INSERT INTO resources (
            resource_name, category, unit, total_quantity, available_quantity,
            allocated_quantity, warehouse_location, status, is_demo_data
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
    """, DEMO_RESOURCES)
    conn.commit()
    print(f"   Inserted {len(DEMO_RESOURCES)} demo resource items.")

    print("[6/6] Verifying database records...")
    counts = {}
    for table in ("states", "districts", "flood_events", "annual_impact", "resources"):
        cursor.execute(f"SELECT COUNT(*) AS cnt FROM {table};")
        counts[table] = cursor.fetchone()["cnt"]

    print("\n" + "=" * 65)
    print("Verification summary:")
    for table, count in counts.items():
        print(f"    {table}: {count} rows")

    assert counts["states"] == len(unique_states), "State count mismatch"
    assert counts["districts"] == 732, "District count mismatch"
    assert counts["flood_events"] == 6876, "Flood events count mismatch"
    assert counts["annual_impact"] == 12, "Annual impact count mismatch"
    assert counts["resources"] == len(DEMO_RESOURCES), "Resource count mismatch"

    print("All counts verified.")
    print("=" * 65 + "\n")
    conn.close()


if __name__ == "__main__":
    seed_database()

"""Gunshot victim data from the City of Chicago, plus a saved archive that doesn't lose cases.

Used by both the Streamlit app (app.py) and the daily GitHub Action (update_snapshot.py).

How the archive protects you:
- Every pull is merged into the archive. A case is never dropped just because the city's
  live data is missing it that day (the city often serves partial data while it updates).
- A case is removed from the archive only when a live pull for its date range has at least
  as many cases as the archive, includes non-fatal shootings, and still leaves that case out.
  That's the city deleting or reclassifying a record, not a half-finished update.
- When the same victim is in both, the copy with the newest 'updated' time wins, so a
  survivor who later dies shows as Fatal.
"""
import json
import os
import time
import urllib.error
import urllib.parse
from datetime import datetime, timezone

import pandas as pd

VICTIMS_URL = "https://data.cityofchicago.org/resource/gumc-mgzr.csv"
# Victim names are left out on purpose
COLUMNS = ["unique_id", "case_number", "date", "block", "victimization_primary",
           "community_area", "age", "sex", "race", "latitude", "longitude", "updated"]
TEXT_COLS = {"unique_id": str, "case_number": str, "community_area": str, "age": str,
             "sex": str, "race": str, "block": str, "victimization_primary": str}
ROW_LIMIT = 50000

HERE = os.path.dirname(os.path.abspath(__file__))
ARCHIVE_CSV = os.path.join(HERE, "data", "victims_archive.csv")
ARCHIVE_META = os.path.join(HERE, "data", "victims_archive.json")


def read_city_csv(url, tries=4, **kwargs):
    """pd.read_csv for the city's portal, retrying its frequent brief 'Service unavailable' errors."""
    for attempt in range(tries):
        try:
            return pd.read_csv(url, **kwargs)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1:
                raise
        except urllib.error.URLError:
            if attempt == tries - 1:
                raise
        time.sleep(2 * (attempt + 1))


def fetch(start, bbox=None):
    """Gunshot victims since `start` (YYYY-MM-DD), optionally inside bbox (west, south, east, north)."""
    where = f"date >= '{start}T00:00:00' AND gunshot_injury_i = 'YES'"
    if bbox is not None:
        west, south, east, north = bbox
        where += (f" AND latitude BETWEEN {south} AND {north}"
                  f" AND longitude BETWEEN {west} AND {east}")
    params = {"$select": ", ".join(COLUMNS), "$where": where,
              "$order": "date ASC", "$limit": ROW_LIMIT}
    df = read_city_csv(f"{VICTIMS_URL}?{urllib.parse.urlencode(params)}",
                       parse_dates=["date", "updated"], dtype=TEXT_COLS)
    if len(df) >= ROW_LIMIT:
        raise ValueError(f"City returned {ROW_LIMIT} rows, the most allowed. Some were cut off.")
    return df


def victim_key(df):
    """One key per victim that stays the same if the record type changes.

    unique_id looks like 'SHOOT-JE123456-#1' or 'HOM-JE123456-#1'. The prefix can change when a
    shooting victim later dies, so the key is case number + victim number. Rows that don't fit
    that pattern fall back to unique_id.
    """
    uid = df["unique_id"].astype(str)
    num = uid.str.extract(r"(#\d+)\s*$")[0]
    case = df["case_number"].astype(str).str.strip()
    ok = num.notna() & df["case_number"].notna() & (case != "")
    return (case + num).where(ok, uid)


def looks_complete(live, archive_in_range_count):
    """True if a live pull can be trusted to remove cases from the archive."""
    has_nonfatal = len(live) > 0 and (live["victimization_primary"] != "HOMICIDE").any()
    return has_nonfatal and len(live) >= archive_in_range_count


def merge(archive, live, live_start):
    """Combine the archive with a live pull that covers dates >= live_start.

    Returns (merged, filled): filled = how many cases came from the archive because the live
    pull was missing them.
    """
    if archive is None or archive.empty:
        return live.reset_index(drop=True), 0
    a = archive.assign(_k=victim_key(archive))
    l = live.assign(_k=victim_key(live))
    in_range = a["date"] >= pd.Timestamp(live_start)
    missing = in_range & ~a["_k"].isin(l["_k"])
    if looks_complete(live, int(in_range.sum())):
        a, filled = a[~missing], 0          # city removed these on purpose
    else:
        filled = int(missing.sum())         # city's live data is short; keep ours
    both = pd.concat([a, l], ignore_index=True)
    # Newest 'updated' wins. On a tie, the live copy wins (it comes after, stable sort).
    both = both.sort_values("updated", kind="stable", na_position="first")
    both = both.drop_duplicates("_k", keep="last").drop(columns="_k")
    return both.sort_values("date", kind="stable").reset_index(drop=True), filled


def load_archive():
    """(archive DataFrame or None, info dict or None)."""
    if not os.path.exists(ARCHIVE_CSV):
        return None, None
    df = pd.read_csv(ARCHIVE_CSV, parse_dates=["date", "updated"], dtype=TEXT_COLS)
    info = None
    if os.path.exists(ARCHIVE_META):
        with open(ARCHIVE_META) as f:
            info = json.load(f)
    return df, info


def save_archive(df, info):
    os.makedirs(os.path.dirname(ARCHIVE_CSV), exist_ok=True)
    # Fixed row order, so git only sees real changes
    df = df[COLUMNS].sort_values(["date", "unique_id"], kind="stable")
    df.to_csv(ARCHIVE_CSV, index=False, date_format="%Y-%m-%dT%H:%M:%S")
    info = {"saved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **info}
    with open(ARCHIVE_META, "w") as f:
        json.dump(info, f, indent=2)

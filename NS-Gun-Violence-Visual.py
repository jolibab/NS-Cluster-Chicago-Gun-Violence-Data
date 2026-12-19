"""Northside Cluster gunshot victim tracker (Streamlit).

Service area, convener organizations: from the Northside Cluster My Maps.
Gunshot victims: City of Chicago data portal (gumc-mgzr), merged with a saved archive
(data/victims_archive.csv) that a daily GitHub Action keeps up to date. See victims_store.py.
Police stations: City of Chicago data portal (z8bn-74gv).
"""
import io
import zipfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import altair as alt
import folium
import numpy as np
import pandas as pd
import streamlit as st
from folium.plugins import BeautifyIcon, HeatMap
from matplotlib.path import Path
from streamlit_folium import st_folium

from victims_store import VICTIMS_URL, fetch, load_archive, merge, read_city_csv

# ---------------- Settings ----------------
MAP_ID = "17x3C7yFn4V9Cz57ZE00wiW3zzzaERNM"        # Northside Cluster My Maps
CONVENER_LAYER = "Convener Organizations"          # layer name on the map
POLICE_URL = "https://data.cityofchicago.org/resource/z8bn-74gv.csv"
KML = "http://www.opengis.net/kml/2.2"
NS = {"kml": KML}
RACE_LABELS = {"BLK": "Black", "WWH": "White Hispanic", "WBH": "Black Hispanic",
               "WHI": "White", "API": "Asian/Pacific Islander", "UNKNOWN": "Unknown"}
SEX_LABELS = {"M": "Male", "F": "Female", "UNKNOWN": "Unknown"}
CHICAGO = ZoneInfo("America/Chicago")   # Streamlit Cloud runs on UTC; city data is Chicago time
HISTORY_YEARS = 5      # full years shown before the current one
PROGRAM_START = 2024   # conveners program started Jan 1, 2024
OFFICE = {"name": "Rincon Family Services, 3720 N Kedzie Ave",
          "lat": 41.948858096209, "lon": -87.707958124099}   # US Census geocoder

st.set_page_config(page_title="Northside Cluster Gunshot Tracker", layout="wide")


def now_chicago():
    return datetime.now(CHICAGO).replace(tzinfo=None)


# ---------------- Data loading ----------------
@st.cache_data(ttl=24 * 3600, show_spinner="Loading Northside Cluster map...")
def load_map(map_id):
    """Return (service-area boundaries, convener organizations) from the My Maps KML."""
    url = f"https://www.google.com/maps/d/kml?mid={map_id}&forcekml=1"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = urllib.request.urlopen(req, timeout=30).read()
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            data = z.read(next(n for n in z.namelist() if n.lower().endswith(".kml")))
    if b"<kml" not in data[:2000]:
        raise ValueError("Google didn't return KML. Set the map to 'anyone with the link can view'.")
    root = ET.fromstring(data)

    def get_text(el, path):
        f = el.find(path, NS)
        return f.text.strip() if f is not None and f.text else ""

    def coords(txt):
        return [tuple(map(float, c.split(",")[:2])) for c in txt.split()]

    parent = {c: p for p in root.iter() for c in p}

    def folder_of(el):
        node = parent.get(el)
        while node is not None:
            if node.tag == f"{{{KML}}}Folder":
                return get_text(node, "kml:name")
            node = parent.get(node)
        return ""

    boundaries, points = [], []
    for pm in root.iter(f"{{{KML}}}Placemark"):
        name = get_text(pm, "kml:name")
        for ring in pm.findall(".//kml:Polygon/kml:outerBoundaryIs/kml:LinearRing/kml:coordinates", NS):
            if ring.text:
                boundaries.append({"name": name.title(), "coords": coords(ring.text)})
        point = get_text(pm, ".//kml:Point/kml:coordinates")
        if point:
            lon, lat = coords(point)[0]
            points.append({"Layer": folder_of(pm), "Name": name, "lat": lat, "lon": lon})

    if not boundaries:
        raise ValueError("No boundary shapes found on the map.")
    points = pd.DataFrame(points).drop_duplicates(["Name", "lat", "lon"])
    # Police pins are skipped here; the city's official station list is used instead
    conveners = points[(points["Layer"] == CONVENER_LAYER)
                       & ~points["Name"].str.startswith("Chicago Police")].reset_index(drop=True)
    return boundaries, conveners


@st.cache_data(ttl=7 * 24 * 3600, show_spinner="Loading police stations...")
def load_police():
    params = {"$select": "district, district_name, address, latitude, longitude"}
    df = read_city_csv(f"{POLICE_URL}?{urllib.parse.urlencode(params)}", dtype={"district": str})
    df = df[df["district"].str.strip().str.isdigit()].reset_index(drop=True)  # drop Headquarters
    df["Name"] = "District " + df["district"].str.strip() + " (" + df["district_name"] + ")"
    df["address"] = df["address"].str.strip()
    return df.rename(columns={"latitude": "lat", "longitude": "lon"})


@st.cache_data(ttl=3600, show_spinner="Pulling city violence data...")
def load_victims(start, bbox):
    """Gunshot victims inside the map's bounding box: live city data merged with the saved archive.

    Returns (df, pulled_at, status). status keys:
      live_error  - why the live pull failed (None if it worked)
      filled      - cases the live data was missing that came from the archive
      archive_at  - when the daily job last saved the archive (UTC ISO string or None)
    """
    west, south, east, north = bbox
    archive, info = load_archive()
    if archive is not None:
        archive = archive[archive["latitude"].between(south, north)
                          & archive["longitude"].between(west, east)
                          & (archive["date"] >= pd.Timestamp(start))]
    status = {"live_error": None, "filled": 0,
              "archive_at": info.get("saved_at_utc") if info else None}

    try:
        live = fetch(start, bbox)
    except Exception as e:
        live, status["live_error"] = None, str(e)

    if live is not None:
        df, status["filled"] = merge(archive, live, start)
    elif archive is not None and len(archive):
        df = archive.copy()
    else:
        raise RuntimeError(f"The city's data couldn't be reached ({status['live_error']}) "
                           "and there's no saved archive yet.")

    df = df.dropna(subset=["latitude", "longitude"]).reset_index(drop=True)
    # HOMICIDE = victim died. Other values (BATTERY, ROBBERY, etc.) are the crime type
    # for a victim who survived, as of the city's last update.
    df["fatal"] = df["victimization_primary"].eq("HOMICIDE")
    df["Outcome"] = np.where(df["fatal"], "Fatal", "Survived")
    df["Race"] = df["race"].map(RACE_LABELS).fillna(df["race"])
    df["Sex"] = df["sex"].map(SEX_LABELS).fillna(df["sex"])
    df["Age group"] = df["age"].fillna("UNKNOWN").str.title()
    return df, now_chicago(), status


@st.cache_data(ttl=24 * 3600, show_spinner="Loading 5-year history...")
def load_history(first_year):
    """Citywide gunshot victims since Jan 1 of first_year: just date, outcome and location.

    Citywide so the cluster can be compared with the rest of Chicago. About 20k rows.
    """
    params = {"$select": "date, victimization_primary, latitude, longitude",
              "$where": f"date >= '{first_year}-01-01T00:00:00' AND gunshot_injury_i = 'YES' "
                        "AND latitude IS NOT NULL",
              "$limit": 50000}
    df = read_city_csv(f"{VICTIMS_URL}?{urllib.parse.urlencode(params)}", parse_dates=["date"])
    if len(df) >= 50000:
        raise ValueError("History pull hit the 50,000-row limit, so some years are cut off.")
    return df


def haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 6371000 * 2 * np.arcsin(np.sqrt(a))


def add_nearest(df, places, label):
    if len(df) and len(places):
        d = haversine_m(df["latitude"].values[:, None], df["longitude"].values[:, None],
                        places["lat"].values[None, :], places["lon"].values[None, :])
        df[f"Nearest {label}"] = places["Name"].values[d.argmin(axis=1)]
        df[f"Meters to {label}"] = d.min(axis=1).round().astype(int)
    else:
        df[f"Nearest {label}"], df[f"Meters to {label}"] = "", 0


def fmt_utc(iso):
    """'2026-12-18T11:20:03+00:00' -> 'Dec 18, 2026 05:20 AM' in Chicago time."""
    return datetime.fromisoformat(iso).astimezone(CHICAGO).strftime("%b %d, %Y %I:%M %p")


# ---------------- Load ----------------
try:
    boundaries, conveners = load_map(MAP_ID)
    police = load_police()
except Exception as e:
    st.error(f"Couldn't load map data: {e}")
    st.stop()

all_xy = np.array([xy for b in boundaries for xy in b["coords"]])
bbox = (all_xy[:, 0].min(), all_xy[:, 1].min(), all_xy[:, 0].max(), all_xy[:, 1].max())
area_names = [b["name"] for b in boundaries]

# ---------------- Sidebar ----------------
st.sidebar.header("Filters")
today = now_chicago().date()
start = st.sidebar.date_input("Show victims since", today.replace(month=1, day=1))
new_days = st.sidebar.slider("Count as 'new' if it happened in the last N days", 1, 30, 7)
areas = st.sidebar.multiselect("Service areas (from the cluster map)", area_names,
                               default=area_names)
near_m = st.sidebar.slider("'Near a convener' distance (meters, ~200 m = 1 block)",
                           100, 1000, 400, step=50)
if st.sidebar.button("Refresh data now"):
    load_victims.clear()

try:
    victims, pulled_at, status = load_victims(start.isoformat(), bbox)
except Exception as e:
    st.error(f"Couldn't load victim data: {e}")
    st.stop()

# Keep only victims inside the service-area boundaries drawn on the map
pts = victims[["longitude", "latitude"]].values
victims["Service area"] = None
for b in boundaries:
    inside = Path(b["coords"]).contains_points(pts) if len(pts) else np.array([], bool)
    victims.loc[inside & victims["Service area"].isna(), "Service area"] = b["name"]
shoot = victims[victims["Service area"].isin(areas)].reset_index(drop=True)

add_nearest(shoot, conveners, "convener")
add_nearest(shoot, police, "police station")

# "new" = the shooting happened in the last N days.
# The city also edits old records often, so those are listed separately, not as new.
cutoff = pd.Timestamp(now_chicago() - timedelta(days=new_days))
new = shoot[shoot["date"] >= cutoff].sort_values("date", ascending=False)
revised = shoot[(shoot["date"] < cutoff) & (shoot["updated"] >= cutoff)].sort_values("updated", ascending=False)

# ---------------- Header + alert ----------------
st.title("Northside Cluster: Gunshot Victims")
st.markdown("Data: [City of Chicago, Violence Reduction - Victims of Homicides and Non-Fatal Shootings]"
            "(https://data.cityofchicago.org/Public-Safety/Violence-Reduction-Victims-of-Homicides-and-Non-Fa/gumc-mgzr)")
latest = f"Latest incident in data: {shoot['date'].max():%b %d, %Y}." if len(shoot) else "No records for these filters."
archive_note = (f" Saved archive last updated {fmt_utc(status['archive_at'])}."
                if status["archive_at"] else "")
st.caption(f"Data pulled {pulled_at:%b %d, %Y %I:%M %p}. {latest}{archive_note}")

if status["live_error"]:
    st.warning("Couldn't reach the city's data portal right now, so this is the saved archive"
               + (f" from {fmt_utc(status['archive_at'])}" if status["archive_at"] else "")
               + ". Cases since then are missing. Click 'Refresh data now' later.")
elif status["filled"]:
    st.warning(f"The city's live data is missing {status['filled']} case(s) it published before, "
               "probably because it's mid-update. They're filled in from the saved archive, so the "
               "counts below include them. Brand-new cases may still be missing until the city finishes.")
if not status["archive_at"]:
    st.info("No saved archive yet. Run the 'Save victim data snapshot' GitHub Action once so the "
            "app has a copy to fall back on.")

if new.empty:
    st.success(f"No new gunshot victims in the service area in the last {new_days} days.")
else:
    near_new = int((new["Meters to convener"] <= near_m).sum())
    st.error(f"**{len(new)} new gunshot victim(s)** in the last {new_days} days "
             f"({int(new['fatal'].sum())} fatal, {near_new} within {near_m} m of a convener). "
             "They're at the top of the list below.")

c1, c2, c3, c4 = st.columns(4)
c1.metric(f"Victims since {start:%b %d}", len(shoot))
c2.metric("Fatal", int(shoot["fatal"].sum()))
c3.metric("Survived", int((~shoot["fatal"]).sum()))
c4.metric(f"New (last {new_days} days)", len(new))

# ---------------- Most recent cases (click a row to find it on the map) ----------------
show_cols = {"date": "Date", "block": "Block", "Service area": "Service area",
             "Outcome": "Outcome", "Age group": "Age group", "Sex": "Sex", "Race": "Race",
             "Nearest convener": "Nearest convener", "Meters to convener": "Meters to convener",
             "Nearest police station": "Nearest police station",
             "Meters to police station": "Meters to police station"}

st.subheader("10 most recent cases")
st.caption("Click a row to zoom to that case on the map. Numbers match the pins.")
recent = shoot.sort_values("date", ascending=False).head(max(10, len(new))).reset_index(drop=True)
recent.insert(0, "#", range(1, len(recent) + 1))
selected = None
if recent.empty:
    st.write("None.")
else:
    event = st.dataframe(recent[["#"] + list(show_cols)].rename(columns=show_cols),
                         hide_index=True, width="stretch", key="recent_table",
                         on_select="rerun", selection_mode="single-row")
    rows = event.selection.rows if event is not None else []
    if rows:
        selected = int(rows[0])

# ---------------- Map ----------------
if selected is not None:
    center, zoom = [recent.loc[selected, "latitude"], recent.loc[selected, "longitude"]], 16
else:
    center, zoom = [all_xy[:, 1].mean(), all_xy[:, 0].mean()], 12
m = folium.Map(location=center, zoom_start=zoom, tiles="OpenStreetMap")
if len(shoot):
    HeatMap(shoot[["latitude", "longitude"]].values.tolist(), radius=14, blur=18,
            name="Heatmap").add_to(m)

fg_b = folium.FeatureGroup(name="Service area")
for b in boundaries:
    if b["name"] in areas:
        folium.Polygon([(lat, lon) for lon, lat in b["coords"]], color="#222", weight=1.5,
                       fill=False, tooltip=b["name"]).add_to(fg_b)
fg_b.add_to(m)

fg_c = folium.FeatureGroup(name="Convener organizations")
for _, a in conveners.iterrows():
    folium.CircleMarker([a["lat"], a["lon"]], radius=6, weight=1, color="#2e7d32", fill=True,
                        fill_opacity=0.9, tooltip=f"Convener: {a['Name']}").add_to(fg_c)
fg_c.add_to(m)

fg_p = folium.FeatureGroup(name="Police stations")
for _, p in police.iterrows():
    folium.Marker([p["lat"], p["lon"]], icon=folium.Icon(color="blue", icon="star"),
                  tooltip=f"CPD {p['Name']}, {p['address']}").add_to(fg_p)
fg_p.add_to(m)

folium.Marker([OFFICE["lat"], OFFICE["lon"]], tooltip=OFFICE["name"],
              icon=folium.Icon(color="green", icon="home")).add_to(m)

fg_r = folium.FeatureGroup(name="Most recent cases")
for i, s in recent.iterrows():
    info = (f"<b>#{s['#']} {s['date']:%b %d, %Y %I:%M %p}</b><br>{s['block']}<br>"
            f"{s['Service area']} | {s['Outcome']}<br>{s['Age group']} {s['Sex']}, {s['Race']}<br>"
            f"{s['Meters to convener']} m from {s['Nearest convener']}<br>"
            f"Police: {s['Nearest police station']}")
    is_sel = i == selected
    color = "#000000" if is_sel else ("#c62828" if s["fatal"] else "#ef6c00")
    folium.Marker(
        [s["latitude"], s["longitude"]],
        icon=BeautifyIcon(icon_shape="marker", number=int(s["#"]), border_color=color,
                          text_color=color, border_width=3 if is_sel else 2),
        tooltip=f"#{s['#']} {s['date']:%b %d} | {s['block']} | {s['Outcome']}",
        popup=folium.Popup(info, max_width=260, show=is_sel),
        z_index_offset=1000 if is_sel else 0,
    ).add_to(fg_r)
fg_r.add_to(m)

folium.LayerControl(collapsed=True).add_to(m)
st_folium(m, height=620, use_container_width=True, returned_objects=[],
          key=f"map_{selected}")
st.caption("Pins: red = fatal, orange = survived, black = selected case. "
           "Green house = Rincon (3720 N Kedzie). Green dots = conveners. Blue stars = police stations.")

# ---------------- Tables + charts ----------------

with st.expander(f"Older cases the city updated in the last {new_days} days ({len(revised)})"):
    st.caption("These happened earlier but the city changed the record recently. "
               "Most are minor corrections. Check the Outcome column for cases that changed to Fatal.")
    if len(revised):
        cols = {"updated": "City updated", **show_cols}
        st.dataframe(revised[list(cols)].rename(columns=cols), hide_index=True, width="stretch")

left, right = st.columns(2)
with left:
    st.subheader("By service area")
    st.bar_chart(shoot["Service area"].value_counts().reindex(areas, fill_value=0)
                 .rename("Victims"), horizontal=True)
with right:
    st.subheader("By month")
    by_month = shoot.set_index("date").resample("MS").size().rename("Victims")
    by_month.index = by_month.index.strftime("%Y-%m")
    st.bar_chart(by_month)

# ---------------- Year-by-year trend ----------------
st.subheader("Year by year: before and since the conveners program")
try:
    hist = load_history(today.year - HISTORY_YEARS)
except Exception as e:
    hist = None
    st.warning(f"Couldn't load the 5-year history: {e}")

if hist is not None:
    hpts = hist[["longitude", "latitude"]].values
    in_cluster = np.zeros(len(hist), bool)
    for b in boundaries:
        if b["name"] in areas:
            in_cluster |= Path(b["coords"]).contains_points(hpts)
    hist["Where"] = np.where(in_cluster, "Northside Cluster", "Rest of Chicago")
    hist["Type"] = np.where(hist["victimization_primary"].eq("HOMICIDE"), "Fatal", "Non-fatal")
    hist["Year"] = hist["date"].dt.year

    same_period = st.toggle(f"Compare the same stretch of every year (Jan 1 to {today:%b %d})",
                            value=True,
                            help="This year isn't over. Turn this off to see full-year totals, "
                                 "with this year counted only so far.")
    if same_period:
        md = hist["date"].dt.month * 100 + hist["date"].dt.day
        hist = hist[md <= today.month * 100 + today.day]

    years = list(range(today.year - HISTORY_YEARS, today.year + 1))
    labels = {y: str(y) for y in years}
    if not same_period:
        labels[today.year] = f"{today.year} (so far)"
    order = [labels[y] for y in years]
    pre_years = [y for y in years if y < PROGRAM_START]

    counts = (hist.groupby(["Where", "Year", "Type"]).size()
              .unstack("Type", fill_value=0)
              .reindex(pd.MultiIndex.from_product([["Northside Cluster", "Rest of Chicago"], years],
                                                  names=["Where", "Year"]), fill_value=0)
              .reindex(columns=["Fatal", "Non-fatal"], fill_value=0))
    counts["Total"] = counts["Fatal"] + counts["Non-fatal"]
    counts = counts.reset_index()
    counts["Label"] = counts["Year"].map(labels)

    # Dashed line at the end of 2023 = start of the program
    start_x = alt.X("Label:O", sort=order, bandPosition=1)
    program_band = (alt.Chart(pd.DataFrame({"Label": [labels[PROGRAM_START - 1]]}))
                    .mark_rule(color="#2e7d32", strokeDash=[6, 4], size=2)
                    .encode(x=start_x))
    program_text = (alt.Chart(pd.DataFrame({"Label": [labels[PROGRAM_START - 1]],
                                            "t": ["Conveners program starts"]}))
                    .mark_text(align="left", baseline="top", dx=12, dy=4, color="#2e7d32",
                               fontWeight="bold")
                    .encode(x=start_x, y=alt.value(0), text="t:N"))

    cl = counts[counts["Where"] == "Northside Cluster"].melt(
        id_vars=["Label"], value_vars=["Fatal", "Non-fatal"], var_name="Type", value_name="Victims")
    bars = (alt.Chart(cl).mark_bar()
            .encode(x=alt.X("Label:O", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelAlign="center"),
                          scale=alt.Scale(paddingInner=0.2)),
                    y=alt.Y("Victims:Q", title="Gunshot victims in the cluster"),
                    color=alt.Color("Type:N", scale=alt.Scale(domain=["Fatal", "Non-fatal"],
                                                              range=["#c62828", "#ef6c00"]),
                                    legend=alt.Legend(orient="top", title=None)),
                    order=alt.Order("Type:N", sort="ascending"),
                    tooltip=["Label:N", "Type:N", "Victims:Q"]))

    # Index: each area's pre-program average (years before 2024) = 100
    base = (counts[counts["Year"].isin(pre_years)].groupby("Where")["Total"].mean()
            .replace(0, np.nan))
    counts["Index"] = (counts["Total"] / counts["Where"].map(base) * 100).round(0)
    lines = (alt.Chart(counts).mark_line(point=True)
             .encode(x=alt.X("Label:O", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelAlign="center"),
                          scale=alt.Scale(paddingInner=0.2)),
                     y=alt.Y("Index:Q", title=f"Victims vs. {pre_years[0]}-{pre_years[-1]} average (=100)"),
                     color=alt.Color("Where:N", scale=alt.Scale(
                         domain=["Northside Cluster", "Rest of Chicago"], range=["#1565c0", "#9e9e9e"]),
                         legend=alt.Legend(orient="top", title=None)),
                     tooltip=["Where:N", "Label:N", "Total:Q", "Index:Q"]))
    rule100 = alt.Chart(pd.DataFrame({"y": [100]})).mark_rule(strokeDash=[4, 4], color="#666").encode(y="y:Q")

    # Straight-line trend for each period: before the program, and since it started.
    # In full-year mode the current (unfinished) year is left out of the trend.
    post_years = [y for y in years if y >= PROGRAM_START and (same_period or y < today.year)]
    periods = [(f"Before ({pre_years[0]}-{pre_years[-1]})", pre_years),
               (f"Since program ({post_years[0]}-{post_years[-1]})", post_years)]
    fits, slope_rows = [], []
    for where in ["Northside Cluster", "Rest of Chicago"]:
        c = counts[counts["Where"] == where].set_index("Year")
        for period, ys in periods:
            if len(ys) < 2:
                continue
            per_year, icpt = np.polyfit(ys, c.loc[ys, "Total"], 1)
            idx_per_year, idx_icpt = np.polyfit(ys, c.loc[ys, "Index"], 1)
            slope_rows.append({"Area": where, "Period": period,
                               "Change in victims per year": f"{per_year:+.0f}",
                               "Change per year, % of baseline": f"{idx_per_year:+.1f}%"})
            for y in (ys[0], ys[-1]):
                fits.append({"Where": where, "Period": period, "Label": labels[y],
                             "Fit": per_year * y + icpt, "Index fit": idx_per_year * y + idx_icpt})
    fits = pd.DataFrame(fits)

    trend_x = alt.X("Label:O", sort=order)
    bar_trend = (alt.Chart(fits[fits["Where"] == "Northside Cluster"])
                 .mark_line(color="#212121", strokeDash=[2, 3], strokeWidth=2.5)
                 .encode(x=trend_x, y="Fit:Q", detail="Period:N"))
    line_trend = (alt.Chart(fits).mark_line(strokeDash=[2, 3], strokeWidth=2, opacity=0.8)
                  .encode(x=trend_x, y="Index fit:Q", detail="Period:N",
                          color=alt.Color("Where:N", legend=None, scale=alt.Scale(
                              domain=["Northside Cluster", "Rest of Chicago"],
                              range=["#1565c0", "#9e9e9e"]))))

    t1, t2 = st.columns(2)
    with t1:
        st.caption("Northside Cluster, fatal and non-fatal, with the trend before and since the program")
        st.altair_chart(alt.layer(program_band, bars, bar_trend, program_text), width="stretch")
    with t2:
        st.caption(f"Cluster and rest of Chicago, each indexed to its own "
                   f"{pre_years[0]}-{pre_years[-1]} average (=100)")
        st.altair_chart(alt.layer(program_band, rule100, lines, line_trend, program_text),
                        width="stretch")

    st.markdown("**Trend per year, before and since the conveners program**")
    st.dataframe(pd.DataFrame(slope_rows), hide_index=True, width="stretch")

    table = counts[counts["Where"] == "Northside Cluster"][["Label", "Fatal", "Non-fatal", "Total"]]
    rest = counts[counts["Where"] == "Rest of Chicago"].set_index("Label")["Total"]
    table = table.assign(**{"Rest of Chicago": table["Label"].map(rest)}).rename(columns={"Label": "Year"})
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption(f"Dashed green line = conveners program start (Jan {PROGRAM_START}). Dotted lines = "
               "straight-line trend for each period. '% of baseline' is the yearly change as a "
               f"share of that area's {pre_years[0]}-{pre_years[-1]} average, so the cluster and "
               "the city can be compared directly. Counts are gunshot victims, fatal and non-fatal. "
               + (f"Every year covers the same Jan 1 to {today:%b %d} window."
                  if same_period else
                  f"{today.year} is only partly over, so it's left out of the trend."))

st.subheader("Who the victims are")
a1, a2, a3 = st.columns(3)
with a1:
    st.caption("Age group")
    st.bar_chart(shoot["Age group"].value_counts().sort_index().rename("Victims"))
with a2:
    st.caption("Sex")
    st.bar_chart(shoot["Sex"].value_counts().rename("Victims"))
with a3:
    st.caption("Race/ethnicity")
    st.bar_chart(shoot["Race"].value_counts().rename("Victims"), horizontal=True)

with st.expander("All records"):
    st.dataframe(shoot[list(show_cols)].rename(columns=show_cols)
                 .sort_values("Date", ascending=False), hide_index=True, width="stretch")

st.caption("Service area and convener organizations: Northside Cluster map. Victims: City of "
           "Chicago Data Portal, Violence Reduction - Victims of Homicides and Non-Fatal Shootings "
           "(gumc-mgzr), gunshot injuries only, merged with a daily saved copy so cases don't "
           "vanish while the city updates. Police stations: City of Chicago Data Portal "
           "(z8bn-74gv). 'Survived' means alive as of the city's last update. The city publishes "
           "with about a 1-2 day lag and moves each point about a block from the real location, "
           "so cases right on a boundary line may land on either side.")

"""Northside Cluster gunshot victim tracker (Streamlit).

Service area, convener organizations: from the Northside Cluster My Maps.
Gunshot victims: City of Chicago data portal (gumc-mgzr).
Police stations: City of Chicago data portal (z8bn-74gv).
"""
import io
import json
import os
import tempfile
import zipfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

import folium
import numpy as np
import pandas as pd
import streamlit as st
from folium.plugins import BeautifyIcon, HeatMap
from matplotlib.path import Path
from streamlit_folium import st_folium

# ---------------- Settings ----------------
MAP_ID = "17x3C7yFn4V9Cz57ZE00wiW3zzzaERNM"        # Northside Cluster My Maps
CONVENER_LAYER = "Convener Organizations"          # layer name on the map
VICTIMS_URL = "https://data.cityofchicago.org/resource/gumc-mgzr.csv"
POLICE_URL = "https://data.cityofchicago.org/resource/z8bn-74gv.csv"
KML = "http://www.opengis.net/kml/2.2"
NS = {"kml": KML}
RACE_LABELS = {"BLK": "Black", "WWH": "White Hispanic", "WBH": "Black Hispanic",
               "WHI": "White", "API": "Asian/Pacific Islander", "UNKNOWN": "Unknown"}
SEX_LABELS = {"M": "Male", "F": "Female", "UNKNOWN": "Unknown"}
BACKUP_CSV = os.path.join(tempfile.gettempdir(), "ns_victims_backup.csv")
BACKUP_META = os.path.join(tempfile.gettempdir(), "ns_victims_backup.json")
OFFICE = {"name": "Rincon Family Services, 3720 N Kedzie Ave",
          "lat": 41.948858096209, "lon": -87.707958124099}   # US Census geocoder

st.set_page_config(page_title="Northside Cluster Gunshot Tracker", layout="wide")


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
    df = pd.read_csv(f"{POLICE_URL}?{urllib.parse.urlencode(params)}", dtype={"district": str})
    df = df[df["district"].str.strip().str.isdigit()].reset_index(drop=True)  # drop Headquarters
    df["Name"] = "District " + df["district"].str.strip() + " (" + df["district_name"] + ")"
    df["address"] = df["address"].str.strip()
    return df.rename(columns={"latitude": "lat", "longitude": "lon"})


@st.cache_data(ttl=3600, show_spinner="Pulling city violence data...")
def load_victims(start, bbox):
    """Gunshot victims inside the map's bounding box. Exact service-area filter happens after."""
    west, south, east, north = bbox
    params = {
        # victim names are left out on purpose
        "$select": "unique_id, case_number, date, block, victimization_primary, community_area, "
                   "age, sex, race, latitude, longitude, updated",
        "$where": f"date >= '{start}T00:00:00' AND gunshot_injury_i = 'YES' "
                  f"AND latitude BETWEEN {south} AND {north} "
                  f"AND longitude BETWEEN {west} AND {east}",
        "$order": "date ASC",
        "$limit": 50000,
    }
    df = pd.read_csv(f"{VICTIMS_URL}?{urllib.parse.urlencode(params)}",
                     parse_dates=["date", "updated"])
    pulled_at, note = datetime.now(), None
    complete = len(df) > 0 and (df["victimization_primary"] != "HOMICIDE").any()
    if complete:
        # Save a copy of every full pull, to fall back on if the city's data is incomplete later
        try:
            df.to_csv(BACKUP_CSV, index=False)
            json.dump({"pulled_at": pulled_at.isoformat(), "start": start, "bbox": list(bbox)},
                      open(BACKUP_META, "w"))
        except OSError:
            pass
    else:
        try:
            meta = json.load(open(BACKUP_META))
            if meta["start"] <= start and meta["bbox"] == list(bbox):
                df = pd.read_csv(BACKUP_CSV, parse_dates=["date", "updated"])
                df = df[df["date"] >= pd.Timestamp(start)]
                pulled_at = datetime.fromisoformat(meta["pulled_at"])
                note = "backup"
            else:
                note = "incomplete"
        except (OSError, ValueError, KeyError):
            note = "incomplete"
    df = df.dropna(subset=["latitude", "longitude"]).reset_index(drop=True)
    # HOMICIDE = victim died. Other values (BATTERY, ROBBERY, etc.) are the crime type
    # for a victim who survived, as of the city's last update.
    df["fatal"] = df["victimization_primary"].eq("HOMICIDE")
    df["Outcome"] = np.where(df["fatal"], "Fatal", "Survived")
    df["Race"] = df["race"].map(RACE_LABELS).fillna(df["race"])
    df["Sex"] = df["sex"].map(SEX_LABELS).fillna(df["sex"])
    df["Age group"] = df["age"].fillna("UNKNOWN").str.title()
    return df, pulled_at, note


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
start = st.sidebar.date_input("Show victims since", date(date.today().year, 1, 1))
new_days = st.sidebar.slider("Count as 'new' if it happened in the last N days", 1, 30, 7)
areas = st.sidebar.multiselect("Service areas (from the cluster map)", area_names,
                               default=area_names)
near_m = st.sidebar.slider("'Near a convener' distance (meters, ~200 m = 1 block)",
                           100, 1000, 400, step=50)
if st.sidebar.button("Refresh data now"):
    load_victims.clear()

try:
    victims, pulled_at, data_note = load_victims(start.isoformat(), bbox)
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
cutoff = pd.Timestamp(datetime.now() - timedelta(days=new_days))
new = shoot[shoot["date"] >= cutoff].sort_values("date", ascending=False)
revised = shoot[(shoot["date"] < cutoff) & (shoot["updated"] >= cutoff)].sort_values("updated", ascending=False)

# ---------------- Header + alert ----------------
st.title("Northside Cluster: Gunshot Victims")
st.markdown("Data: [City of Chicago, Violence Reduction - Victims of Homicides and Non-Fatal Shootings]"
            "(https://data.cityofchicago.org/Public-Safety/Violence-Reduction-Victims-of-Homicides-and-Non-Fa/gumc-mgzr)")
latest = f"Latest incident in data: {shoot['date'].max():%b %d, %Y}." if len(shoot) else "No records for these filters."
st.caption(f"Data pulled {pulled_at:%b %d, %Y %I:%M %p}. {latest}")
if data_note == "backup":
    st.warning(f"The city's data is incomplete right now (homicides only). Showing the last "
               f"full copy, saved {pulled_at:%b %d, %Y %I:%M %p}. Cases since then may be missing.")
elif data_note == "incomplete":
    st.warning("The city's data is returning homicides only right now, with no non-fatal "
               "shootings, and there's no saved full copy yet. Counts below are incomplete. "
               "Click 'Refresh data now' in a few hours.")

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
           "(gumc-mgzr), gunshot injuries only. Police stations: City of Chicago Data Portal "
           "(z8bn-74gv). 'Survived' means alive as of the city's last update. The city publishes "
           "with about a 1-2 day lag and moves each point about a block from the real location, "
           "so cases right on a boundary line may land on either side.")

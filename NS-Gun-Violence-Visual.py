"""Northside Cluster gunshot victim tracker (Streamlit). English / Spanish.

Service area, convener organizations: from the Northside Cluster My Maps.
Gunshot victims: City of Chicago data portal (gumc-mgzr), merged with a saved archive
(data/victims_archive.csv) that a daily GitHub Action keeps up to date. See victims_store.py.
Police stations: City of Chicago data portal (z8bn-74gv).
Colors: Rincon Family Services palette. Theme colors also live in .streamlit/config.toml.
"""
import html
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
CHICAGO = ZoneInfo("America/Chicago")   # Streamlit Cloud runs on UTC; city data is Chicago time
HISTORY_YEARS = 5      # full years shown before the current one
PROGRAM_START = 2024   # conveners program started Jan 1, 2024
OFFICE = {"name": "Rincon Family Services, 3720 N Kedzie Ave",
          "lat": 41.948858096209, "lon": -87.707958124099}   # US Census geocoder

# Rincon Family Services colors
GREEN = "#3A7D44"        # buttons, cluster line
DARK_GREEN = "#1E4D2B"   # headings, text
GOLD = "#E3B23C"         # sun / accents, non-fatal
TAN = "#C9A04A"
PALE_YELLOW = "#F5E49C"  # banner
CREAM = "#FBF6E1"
FATAL = "#A63D32"        # muted brick red, kept so "fatal" still reads as fatal
GREY = "#9E9E9E"

st.set_page_config(page_title="Northside Cluster Gunshot Tracker", layout="wide",
                   initial_sidebar_state="collapsed")   # filters hidden until opened

# ---------------- Translations ----------------
TEXT = {
    "en": {
        "title": "Northside Cluster: Gunshot Victims",
        "banner": "<b>Northside Cluster</b> gunshot victim tracker, from Rincon Family Services "
                  "and the cluster's convener organizations.",
        "data_link": "Data: [City of Chicago, Violence Reduction - Victims of Homicides and "
                     "Non-Fatal Shootings](https://data.cityofchicago.org/Public-Safety/"
                     "Violence-Reduction-Victims-of-Homicides-and-Non-Fa/gumc-mgzr)",
        "map_error": "Couldn't load map data: {e}",
        "victim_error": "Couldn't load victim data: {e}",
        "filters": "Filters",
        "filters_tab": "FILTERS",
        "since": "Show victims since",
        "new_days": "Count as 'new' if it happened in the last N days",
        "areas": "Service areas (from the cluster map)",
        "near": "'Near a convener' distance (meters, ~200 m = 1 block)",
        "refresh": "Refresh data now",
        "latest": "Latest incident in data: {d}.",
        "no_records": "No records for these filters.",
        "pulled": "Data pulled {d}.",
        "archive_saved": "Saved archive last updated {d}.",
        "live_down": "Couldn't reach the city's data portal right now, so this is the saved "
                     "archive{frm}. Cases since then are missing. Click 'Refresh data now' later.",
        "from": " from {d}",
        "filled": "The city's live data is missing {n} case(s) it published before, probably "
                  "because it's mid-update. They're filled in from the saved archive, so the counts "
                  "below include them. Brand-new cases may still be missing until the city finishes.",
        "no_archive": "No saved archive yet. Run the 'Save victim data snapshot' GitHub Action once "
                      "so the app has a copy to fall back on.",
        "none_new": "No new gunshot victims in the service area in the last {n} days.",
        "some_new": "**{k} new gunshot victim(s)** in the last {n} days ({f} fatal, {near} within "
                    "{m} m of a convener). They're at the top of the list below.",
        "m_since": "Victims since {d}",
        "m_fatal": "Fatal",
        "m_survived": "Survived",
        "m_new": "New (last {n} days)",
        "recent": "10 most recent cases",
        "recent_help": "Pick a case number to zoom to it on the map. Numbers match the pins.",
        "zoom_to": "Zoom the map to case #",
        "shade_note": "Light yellow rows = happened in the last 10 days. Scroll the list to see all.",
        "reset_map": "Show the whole service area",
        "none": "None.",
        "search": "Search",
        "search_ph": "Type a street, area, convener, age...",
        "showing": "Showing {k} of {n}",
        "pins": "Zoom with the + / - buttons. Pins: red = fatal, gold = survived, black = selected case. Green house = Rincon "
                "(3720 N Kedzie). Green dots = conveners. Blue stars = police stations.",
        "lyr_heat": "Heatmap", "lyr_area": "Service area", "lyr_conv": "Convener organizations",
        "lyr_police": "Police stations", "lyr_recent": "Most recent cases",
        "convener": "Convener", "police": "Police", "m_from": "{m} m from {p}",
        "revised": "Older cases the city updated in the last {n} days ({k})",
        "revised_help": "These happened earlier but the city changed the record recently. Most are "
                        "minor corrections. Check the Outcome column for cases that changed to Fatal.",
        "by_area": "By service area", "by_month": "By month", "victims": "Victims",
        "trend_title": "Year by year: before and since the conveners program",
        "hist_error": "Couldn't load the 5-year history: {e}",
        "same_period": "Compare the same stretch of every year (Jan 1 to {d})",
        "same_period_help": "This year isn't over. Turn this off to see full-year totals, with "
                            "this year counted only so far.",
        "so_far": "{y} (so far)",
        "before": "Before ({a}-{b})", "since_prog": "Since program ({a}-{b})",
        "program_starts": "Conveners program starts",
        "y_cluster": "Gunshot victims in the cluster",
        "y_index": "Victims vs. {a}-{b} average (=100)",
        "cap_bars": "Northside Cluster, fatal and non-fatal, with the trend before and since the program",
        "cap_index": "Cluster and rest of Chicago, each indexed to its own {a}-{b} average (=100)",
        "slope_title": "Trend per year, before and since the conveners program",
        "c_area": "Area", "c_period": "Period", "c_per_year": "Change in victims per year",
        "c_pct": "Change per year, % of baseline", "c_year": "Year", "c_total": "Total",
        "cluster": "Northside Cluster", "rest": "Rest of Chicago",
        "fatal": "Fatal", "nonfatal": "Non-fatal",
        "trend_note": "Dashed green line = conveners program start (Jan {p}). Dotted lines = "
                      "straight-line trend for each period. '% of baseline' is the yearly change as "
                      "a share of that area's {a}-{b} average, so the cluster and the city can be "
                      "compared directly. Counts are gunshot victims, fatal and non-fatal. ",
        "trend_same": "Every year covers the same Jan 1 to {d} window.",
        "trend_full": "{y} is only partly over, so it's left out of the trend.",
        "who": "Who the victims are", "age": "Age group", "sex": "Sex", "race": "Race/ethnicity",
        "all": "All records",
        "footer": "Service area and convener organizations: Northside Cluster map. Victims: City of "
                  "Chicago Data Portal, Violence Reduction - Victims of Homicides and Non-Fatal "
                  "Shootings (gumc-mgzr), gunshot injuries only, merged with a daily saved copy so "
                  "cases don't vanish while the city updates. Police stations: City of Chicago Data "
                  "Portal (z8bn-74gv). 'Survived' means alive as of the city's last update. The city "
                  "publishes with about a 1-2 day lag and moves each point about a block from the "
                  "real location, so cases right on a boundary line may land on either side.",
    },
    "es": {
        "title": "Northside Cluster: Víctimas de disparos",
        "banner": "Seguimiento de víctimas de disparos del <b>Northside Cluster</b>, de Rincon "
                  "Family Services y las organizaciones convocantes del cluster.",
        "data_link": "Datos: [Ciudad de Chicago, Violence Reduction - Victims of Homicides and "
                     "Non-Fatal Shootings](https://data.cityofchicago.org/Public-Safety/"
                     "Violence-Reduction-Victims-of-Homicides-and-Non-Fa/gumc-mgzr)",
        "map_error": "No se pudieron cargar los datos del mapa: {e}",
        "victim_error": "No se pudieron cargar los datos de víctimas: {e}",
        "filters": "Filtros",
        "filters_tab": "FILTROS",
        "since": "Mostrar víctimas desde",
        "new_days": "Contar como 'nuevo' si ocurrió en los últimos N días",
        "areas": "Áreas de servicio (del mapa del cluster)",
        "near": "Distancia 'cerca de un convocante' (metros, ~200 m = 1 cuadra)",
        "refresh": "Actualizar datos ahora",
        "latest": "Incidente más reciente en los datos: {d}.",
        "no_records": "No hay registros con estos filtros.",
        "pulled": "Datos obtenidos el {d}.",
        "archive_saved": "Copia guardada actualizada el {d}.",
        "live_down": "No se pudo conectar con el portal de datos de la ciudad, así que esta es la "
                     "copia guardada{frm}. Faltan los casos posteriores. Haga clic en 'Actualizar "
                     "datos ahora' más tarde.",
        "from": " del {d}",
        "filled": "A los datos de la ciudad les faltan {n} caso(s) que ya había publicado, "
                  "probablemente porque se están actualizando. Se completaron con la copia guardada, "
                  "así que los totales los incluyen. Puede que aún falten casos muy recientes.",
        "no_archive": "Todavía no hay copia guardada. Ejecute una vez la acción de GitHub 'Save "
                      "victim data snapshot' para que la aplicación tenga un respaldo.",
        "none_new": "No hay víctimas de disparos nuevas en el área de servicio en los últimos {n} días.",
        "some_new": "**{k} víctima(s) de disparos nueva(s)** en los últimos {n} días ({f} fatal(es), "
                    "{near} a menos de {m} m de un convocante). Aparecen primero en la lista.",
        "m_since": "Víctimas desde {d}",
        "m_fatal": "Fatales",
        "m_survived": "Sobrevivieron",
        "m_new": "Nuevas (últimos {n} días)",
        "recent": "Los 10 casos más recientes",
        "recent_help": "Elija un número de caso para verlo en el mapa. Los números coinciden "
                       "con los marcadores.",
        "zoom_to": "Acercar el mapa al caso #",
        "shade_note": "Filas en amarillo claro = ocurrieron en los últimos 10 días. Desplácese para ver todo.",
        "reset_map": "Ver toda el área de servicio",
        "none": "Ninguno.",
        "search": "Buscar",
        "search_ph": "Escriba una calle, área, convocante, edad...",
        "showing": "Mostrando {k} de {n}",
        "pins": "Use los botones + / - para acercar o alejar. Marcadores: rojo = fatal, dorado = sobrevivió, negro = caso seleccionado. Casa verde "
                "= Rincon (3720 N Kedzie). Puntos verdes = convocantes. Estrellas azules = "
                "estaciones de policía.",
        "lyr_heat": "Mapa de calor", "lyr_area": "Área de servicio",
        "lyr_conv": "Organizaciones convocantes", "lyr_police": "Estaciones de policía",
        "lyr_recent": "Casos más recientes",
        "convener": "Convocante", "police": "Policía", "m_from": "a {m} m de {p}",
        "revised": "Casos anteriores que la ciudad actualizó en los últimos {n} días ({k})",
        "revised_help": "Ocurrieron antes, pero la ciudad cambió el registro hace poco. La mayoría "
                        "son correcciones menores. Revise la columna Resultado por casos que "
                        "cambiaron a Fatal.",
        "by_area": "Por área de servicio", "by_month": "Por mes", "victims": "Víctimas",
        "trend_title": "Año por año: antes y desde el programa de convocantes",
        "hist_error": "No se pudo cargar el historial de 5 años: {e}",
        "same_period": "Comparar el mismo periodo cada año (1 de enero al {d})",
        "same_period_help": "Este año no ha terminado. Desactive esto para ver totales de año "
                            "completo, con este año contado hasta hoy.",
        "so_far": "{y} (hasta hoy)",
        "before": "Antes ({a}-{b})", "since_prog": "Desde el programa ({a}-{b})",
        "program_starts": "Inicio del programa de convocantes",
        "y_cluster": "Víctimas de disparos en el cluster",
        "y_index": "Víctimas vs. promedio {a}-{b} (=100)",
        "cap_bars": "Northside Cluster, fatales y no fatales, con la tendencia antes y desde el programa",
        "cap_index": "Cluster y resto de Chicago, cada uno respecto a su propio promedio {a}-{b} (=100)",
        "slope_title": "Tendencia por año, antes y desde el programa de convocantes",
        "c_area": "Área", "c_period": "Periodo", "c_per_year": "Cambio en víctimas por año",
        "c_pct": "Cambio por año, % de la línea base", "c_year": "Año", "c_total": "Total",
        "cluster": "Northside Cluster", "rest": "Resto de Chicago",
        "fatal": "Fatal", "nonfatal": "No fatal",
        "trend_note": "Línea verde discontinua = inicio del programa de convocantes (ene {p}). "
                      "Líneas punteadas = tendencia lineal de cada periodo. '% de la línea base' es "
                      "el cambio anual como proporción del promedio {a}-{b} de cada área, para "
                      "comparar el cluster con la ciudad. Los totales son víctimas de disparos, "
                      "fatales y no fatales. ",
        "trend_same": "Cada año cubre el mismo periodo, del 1 de enero al {d}.",
        "trend_full": "{y} aún no termina, así que no entra en la tendencia.",
        "who": "Quiénes son las víctimas", "age": "Grupo de edad", "sex": "Sexo",
        "race": "Raza/etnia",
        "all": "Todos los registros",
        "footer": "Área de servicio y organizaciones convocantes: mapa del Northside Cluster. "
                  "Víctimas: Portal de Datos de la Ciudad de Chicago, Violence Reduction - Victims of "
                  "Homicides and Non-Fatal Shootings (gumc-mgzr), solo heridas de bala, combinado con "
                  "una copia diaria para que no desaparezcan casos mientras la ciudad actualiza. "
                  "Estaciones de policía: Portal de Datos de la Ciudad de Chicago (z8bn-74gv). "
                  "'Sobrevivió' significa con vida según la última actualización de la ciudad. La "
                  "ciudad publica con 1-2 días de retraso y mueve cada punto alrededor de una cuadra "
                  "de la ubicación real, así que los casos justo en un límite pueden caer de "
                  "cualquier lado.",
    },
}
COLS = {  # table column headers (kept short so columns stay narrow)
    "en": {"#": "#", "Date": "Date", "Block": "Block", "Area": "Service area",
           "Outcome": "Outcome", "Age": "Age", "Sex": "Sex", "Race": "Race",
           "Convener": "Nearest convener", "Conv m": "Convener (m)",
           "Police": "Nearest police station", "Police m": "Police (m)", "Updated": "City updated",
           "Victim": "Victim"},
    "es": {"#": "#", "Date": "Fecha", "Block": "Cuadra", "Area": "Área de servicio",
           "Outcome": "Resultado", "Age": "Edad", "Sex": "Sexo", "Race": "Raza",
           "Convener": "Convocante más cercano", "Conv m": "Convocante (m)",
           "Police": "Estación de policía más cercana", "Police m": "Policía (m)",
           "Updated": "Actualizado", "Victim": "Víctima"},
}
RACE = {"en": {"BLK": "Black", "WWH": "White Hispanic", "WBH": "Black Hispanic", "WHI": "White",
               "API": "Asian/Pacific Islander", "I": "American Indian", "UNKNOWN": "Unknown"},
        "es": {"BLK": "Afroamericano/a", "WWH": "Hispano/a blanco/a", "WBH": "Hispano/a negro/a",
               "WHI": "Blanco/a", "API": "Asiático/a o isleño/a del Pacífico",
               "I": "Indígena americano/a", "UNKNOWN": "Desconocido"}}
SEX = {"en": {"M": "Male", "F": "Female", "UNKNOWN": "Unknown"},
       "es": {"M": "Masculino", "F": "Femenino", "UNKNOWN": "Desconocido"}}
MONTHS = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
          "es": "ene feb mar abr may jun jul ago sep oct nov dic".split()}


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


# ---------------- Language + look ----------------
head_col, lang_col = st.columns([4, 1], vertical_alignment="center")
with lang_col:
    def keep_one_language():
        # Clicking the selected button again would leave neither selected; keep the last one
        if st.session_state["lang"] is None:
            st.session_state["lang"] = st.session_state.get("lang_last", "English")
        st.session_state["lang_last"] = st.session_state["lang"]

    lang_choice = st.segmented_control("Language / Idioma", ["English", "Español"],
                                       default="English", key="lang",
                                       on_change=keep_one_language,
                                       label_visibility="collapsed")
LANG = "es" if lang_choice == "Español" else "en"


def t(key, **kw):
    return TEXT[LANG][key].format(**kw)


def fmt_date(ts, with_time=False):
    """Dec 12, 2026 (3:32 AM)  /  12 dic 2026 (3:32)"""
    mon = MONTHS[LANG][ts.month - 1]
    if LANG == "es":
        out = f"{ts.day} {mon} {ts.year}"
        return out + f", {ts:%H:%M}" if with_time else out
    out = f"{mon} {ts.day}, {ts.year}"
    return out + f" {ts:%I:%M %p}".replace(" 0", " ") if with_time else out


def fmt_day(d):
    mon = MONTHS[LANG][d.month - 1]
    return f"{d.day} {mon}" if LANG == "es" else f"{mon} {d.day}"


def fmt_utc(iso):
    return fmt_date(datetime.fromisoformat(iso).astimezone(CHICAGO).replace(tzinfo=None), True)


st.markdown(f"""
<style>
  h1, h2, h3 {{ color: {DARK_GREEN} !important; }}
  /* Compact layout: less empty space so the map and list show higher on the page */
  .block-container {{ padding-top: 3.4rem !important; padding-bottom: 1rem !important; }}
  [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {{ gap: 0.8rem; }}
  [data-testid="stMetricValue"] {{ font-size: 2rem !important; }}
  [data-testid="stAlert"] > div {{ padding: 0.65rem 1rem !important; }}
  h3 {{ padding-top: 0.9rem !important; padding-bottom: 0.2rem !important; }}
  /* Green strip on the left edge that opens the filters */
  [data-testid="stExpandSidebarButton"] {{
      position: fixed !important; left: 0; top: 0; width: 34px; height: 100vh;
      background: {GREEN} !important; color: #fff !important; border-radius: 0 !important;
      z-index: 999990; display: flex; flex-direction: column; align-items: center;
      justify-content: flex-start; padding-top: 18px; gap: 14px; cursor: pointer; }}
  [data-testid="stExpandSidebarButton"]:hover {{ background: {DARK_GREEN} !important; }}
  [data-testid="stExpandSidebarButton"] svg, [data-testid="stExpandSidebarButton"] span {{ color: #fff !important; fill: #fff !important; }}
  [data-testid="stExpandSidebarButton"]::after {{
      content: "{t('filters_tab')}"; writing-mode: vertical-rl; transform: rotate(180deg);
      font-weight: 600; letter-spacing: 0.08em; font-size: 0.85rem; color: #fff; }}
  .rincon-head {{ display:flex; align-items:center; gap:14px; padding:2px 0 6px 0;
                  border-bottom:4px solid {GOLD}; margin-bottom:0; }}
  .rincon-sun {{ width:46px; height:23px; border-radius:46px 46px 0 0;
                 background:{GOLD}; box-shadow: 0 -4px 0 0 {TAN} inset; flex:none; }}
  .rincon-title {{ font-size:1.75rem; font-weight:700; color:{DARK_GREEN}; line-height:1.15; }}
  .rincon-banner {{ background:{PALE_YELLOW}; color:{DARK_GREEN}; padding:8px 14px;
                    font-size:1rem; margin:-6px 0 6px 0; border-radius:0 0 6px 6px; }}
  [data-testid="stSidebar"] h2 {{ color:{DARK_GREEN} !important; }}
  [data-testid="stMetricValue"] {{ color:{GREEN}; }}
  [data-testid="stExpander"] summary {{ background:{CREAM}; }}
  .ns-table {{ overflow:auto; border:1px solid #e6dfc0; border-radius:6px; margin-bottom:8px; }}
  .ns-table table {{ width:100%; border-collapse:collapse; font-size:0.86rem; }}
  .ns-table th {{ position:sticky; top:0; background:{CREAM}; color:{DARK_GREEN};
                  text-align:left; font-weight:600; padding:6px 8px; z-index:1;
                  border-bottom:2px solid {GOLD}; }}
  .ns-table td {{ padding:5px 8px; border-bottom:1px solid #eee; vertical-align:top;
                  max-width:170px; overflow-wrap:break-word; }}
  .ns-table .nw {{ white-space:nowrap; }}
  .ns-table .num {{ text-align:right; white-space:nowrap; }}
  .ns-table tr.new td {{ background:#FFF9DB; }}
  .ns-table tr.sel td {{ background:{PALE_YELLOW}; font-weight:600; box-shadow: inset 0 2px 0 {GOLD}, inset 0 -2px 0 {GOLD}; }}
</style>
""", unsafe_allow_html=True)
with head_col:
    st.markdown(f'''<div class="rincon-head"><div class="rincon-sun"></div>
      <div class="rincon-title">{html.escape(t("title"))}</div></div>''', unsafe_allow_html=True)
st.markdown(f'<div class="rincon-banner">{t("banner")}</div>', unsafe_allow_html=True)


def table(df, key, search=False, max_height=None, highlight=None, shade=()):
    """HTML table with narrow, wrapping columns (Streamlit's own grid can't wrap text).

    search: show a search box above the table that's always visible.
    highlight: row position to mark strongly (the case selected on the map).
    shade: row positions to tint light yellow (recent cases).
    """
    if search:
        q = st.text_input(t("search"), key=f"{key}_q", placeholder=t("search_ph"))
        if q.strip():
            hay = df.astype(str).agg(" ".join, axis=1).str.lower()
            mask = np.ones(len(df), bool)
            for word in q.lower().split():
                mask &= hay.str.contains(word, regex=False).values
            st.caption(t("showing", k=int(mask.sum()), n=len(df)))
            df = df[mask]
    c = COLS[LANG]
    numeric = {"#", "Conv m", "Police m"}
    no_wrap = {"Age", "Sex", "Outcome"}

    def cell(k, v):
        v = html.escape(str(v))
        if k in ("Date", "Updated", "Age"):
            v = v.replace("-", "&#8209;")   # non-breaking hyphen: wrap only at the space
        cls = "num" if k in numeric else ("nw" if k in no_wrap else "")
        return f'<td class="{cls}">{v}</td>'

    head = "".join(f'<th class="{"num" if k in numeric else ""}">{html.escape(c[k])}</th>'
                   for k in df.columns)
    rows = []
    for pos, (_, r) in enumerate(df.iterrows()):
        cls = ' class="sel"' if pos == highlight else (' class="new"' if pos in shade else "")
        cells = "".join(cell(k, r[k]) for k in df.columns)
        rows.append(f"<tr{cls}>{cells}</tr>")
    style = f"max-height:{max_height}px;" if max_height else ""
    st.markdown(f'<div class="ns-table" style="{style}"><table><thead><tr>{head}</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table></div>', unsafe_allow_html=True)


def reset_map():
    """Back to the whole service area: clear the picked case and redraw the map."""
    st.session_state["case_pick"] = None
    st.session_state["map_reset"] = st.session_state.get("map_reset", 0) + 1


def display_frame(df, with_updated=False):
    """Case rows -> table with the current language's labels."""
    out = pd.DataFrame({
        "Date": df["date"].dt.strftime("%Y-%m-%d %H:%M"),
        "Block": df["block"],
        "Area": df["Service area"],
        "Outcome": np.where(df["fatal"], t("fatal"),
                            "Sobrevivió" if LANG == "es" else "Survived"),
        "Age": df["Age group"],
        "Sex": df["Sex"],
        "Race": df["Race"],
        "Convener": df["Nearest convener"],
        "Conv m": df["Meters to convener"],
        "Police": df["Nearest police station"],
        "Police m": df["Meters to police station"],
    })
    if with_updated:
        out.insert(0, "Updated", df["updated"].dt.strftime("%Y-%m-%d %H:%M"))
    return out


# ---------------- Load ----------------
try:
    boundaries, conveners = load_map(MAP_ID)
    police = load_police()
except Exception as e:
    st.error(t("map_error", e=e))
    st.stop()

all_xy = np.array([xy for b in boundaries for xy in b["coords"]])
bbox = (all_xy[:, 0].min(), all_xy[:, 1].min(), all_xy[:, 0].max(), all_xy[:, 1].max())
area_names = [b["name"] for b in boundaries]

# ---------------- Sidebar ----------------
st.sidebar.header(t("filters"))
today = now_chicago().date()
start = st.sidebar.date_input(t("since"), today.replace(month=1, day=1),
                              format="MM/DD/YYYY", key="start")
new_days = st.sidebar.slider(t("new_days"), 1, 30, 7, key="new_days")
areas = st.sidebar.multiselect(t("areas"), area_names, default=area_names, key="areas")
near_m = st.sidebar.slider(t("near"), 100, 1000, 400, step=50, key="near_m")
if st.sidebar.button(t("refresh")):
    load_victims.clear()

try:
    victims, pulled_at, status = load_victims(start.isoformat(), bbox)
except Exception as e:
    st.error(t("victim_error", e=e))
    st.stop()

# Keep only victims inside the service-area boundaries drawn on the map
victims = victims.copy()
pts = victims[["longitude", "latitude"]].values
victims["Service area"] = None
for b in boundaries:
    inside = Path(b["coords"]).contains_points(pts) if len(pts) else np.array([], bool)
    victims.loc[inside & victims["Service area"].isna(), "Service area"] = b["name"]
shoot = victims[victims["Service area"].isin(areas)].reset_index(drop=True)
unknown = "Desconocido" if LANG == "es" else "Unknown"
shoot["Race"] = shoot["race"].map(RACE[LANG]).fillna(shoot["race"])
shoot["Sex"] = shoot["sex"].map(SEX[LANG]).fillna(shoot["sex"])
shoot["Age group"] = shoot["age"].fillna("UNKNOWN").replace("UNKNOWN", unknown).str.title()

add_nearest(shoot, conveners, "convener")
add_nearest(shoot, police, "police station")

# "new" = the shooting happened in the last N days.
# The city also edits old records often, so those are listed separately, not as new.
cutoff = pd.Timestamp(now_chicago() - timedelta(days=new_days))
new = shoot[shoot["date"] >= cutoff].sort_values("date", ascending=False)
revised = shoot[(shoot["date"] < cutoff) & (shoot["updated"] >= cutoff)].sort_values("updated", ascending=False)

# ---------------- Data status + alert ----------------
latest = t("latest", d=fmt_date(shoot["date"].max())) if len(shoot) else t("no_records")
archive_note = " " + t("archive_saved", d=fmt_utc(status["archive_at"])) if status["archive_at"] else ""
st.caption(f"{t('data_link')} · {t('pulled', d=fmt_date(pulled_at, True))} {latest}{archive_note}")

if status["live_error"]:
    frm = t("from", d=fmt_utc(status["archive_at"])) if status["archive_at"] else ""
    st.warning(t("live_down", frm=frm))
elif status["filled"]:
    st.warning(t("filled", n=status["filled"]))
if not status["archive_at"]:
    st.info(t("no_archive"))

if new.empty:
    st.success(t("none_new", n=new_days))
else:
    near_new = int((new["Meters to convener"] <= near_m).sum())
    st.error(t("some_new", k=len(new), n=new_days, f=int(new["fatal"].sum()), near=near_new, m=near_m))

c1, c2, c3, c4 = st.columns(4)
c1.metric(t("m_since", d=fmt_day(start)), len(shoot))
c2.metric(t("m_fatal"), int(shoot["fatal"].sum()))
c3.metric(t("m_survived"), int((~shoot["fatal"]).sum()))
c4.metric(t("m_new", n=new_days), len(new))

# ---------------- Most recent cases (click a row to find it on the map) ----------------
st.subheader(t("recent"))
list_col, map_col = st.columns([5, 6], gap="medium")
recent = shoot.sort_values("date", ascending=False).head(max(10, len(new))).reset_index(drop=True)
selected = None
with list_col:
    st.caption(t("recent_help"))
    if recent.empty:
        st.write(t("none"))
    else:
        rec = display_frame(recent)
        # Short version for the side-by-side list: victim details in one column
        rec = pd.DataFrame({"Date": rec["Date"], "Block": rec["Block"], "Area": rec["Area"],
                            "Outcome": rec["Outcome"],
                            "Victim": rec["Age"] + ", " + rec["Sex"] + ", " + rec["Race"],
                            "Convener": rec["Convener"] + " (" + rec["Conv m"].astype(str) + " m)",
                            "Police": rec["Police"] + " (" + rec["Police m"].astype(str) + " m)"})
        rec.insert(0, "#", range(1, len(recent) + 1))
        pick = st.pills(t("zoom_to"), [str(n) for n in rec["#"]], key="case_pick",
                       label_visibility="collapsed")
        selected = int(pick) - 1 if pick else None
        last10 = recent["date"] >= pd.Timestamp(now_chicago() - timedelta(days=10))
        table(rec, key="recent_table", highlight=selected, max_height=520,
              shade=set(np.flatnonzero(last10.values)))
        st.caption(t("shade_note"))

with map_col:
    # ---------------- Map ----------------
    # Map can't be zoomed with the mouse wheel (too easy to do by accident). Use the +/- buttons.
    # It also can't be zoomed out or dragged far past the service area.
    pad = 0.02   # about a mile of room around the service area
    limits = [[bbox[1] - pad, bbox[0] - pad], [bbox[3] + pad, bbox[2] + pad]]
    sel_areas = [b for b in boundaries if b["name"] in areas] or boundaries
    sel_xy = np.array([xy for b in sel_areas for xy in b["coords"]])
    if selected is not None:
        center, zoom = [recent.loc[selected, "latitude"], recent.loc[selected, "longitude"]], 15
    else:
        center = [(sel_xy[:, 1].min() + sel_xy[:, 1].max()) / 2,
                  (sel_xy[:, 0].min() + sel_xy[:, 0].max()) / 2]
        zoom = 12   # whole cluster, close in
    m = folium.Map(location=center, zoom_start=zoom, tiles="OpenStreetMap",
                   min_zoom=11, max_bounds=True, scrollWheelZoom=False,
                   zoomSnap=0.25, zoomDelta=0.5,   # finer steps so the default view fits snugly
                   min_lat=limits[0][0], max_lat=limits[1][0],
                   min_lon=limits[0][1], max_lon=limits[1][1])
    if len(shoot):
        HeatMap(shoot[["latitude", "longitude"]].values.tolist(), radius=14, blur=18,
                name=t("lyr_heat")).add_to(m)

    fg_b = folium.FeatureGroup(name=t("lyr_area"))
    for b in boundaries:
        if b["name"] in areas:
            folium.Polygon([(lat, lon) for lon, lat in b["coords"]], color=DARK_GREEN, weight=1.5,
                           fill=False, tooltip=b["name"]).add_to(fg_b)
    fg_b.add_to(m)

    fg_c = folium.FeatureGroup(name=t("lyr_conv"))
    for _, a in conveners.iterrows():
        folium.CircleMarker([a["lat"], a["lon"]], radius=6, weight=1, color=GREEN, fill=True,
                            fill_opacity=0.9, tooltip=f"{t('convener')}: {a['Name']}").add_to(fg_c)
    fg_c.add_to(m)

    fg_p = folium.FeatureGroup(name=t("lyr_police"))
    for _, p in police.iterrows():
        folium.Marker([p["lat"], p["lon"]], icon=folium.Icon(color="blue", icon="star"),
                      tooltip=f"CPD {p['Name']}, {p['address']}").add_to(fg_p)
    fg_p.add_to(m)

    folium.Marker([OFFICE["lat"], OFFICE["lon"]], tooltip=OFFICE["name"],
                  icon=folium.Icon(color="green", icon="home")).add_to(m)

    fg_r = folium.FeatureGroup(name=t("lyr_recent"))
    for i, s in recent.iterrows():
        outcome = t("fatal") if s["fatal"] else ("Sobrevivió" if LANG == "es" else "Survived")
        info = (f"<b>#{i + 1} {fmt_date(s['date'], True)}</b><br>{s['block']}<br>"
                f"{s['Service area']} | {outcome}<br>{s['Age group']} {s['Sex']}, {s['Race']}<br>"
                f"{t('m_from', m=s['Meters to convener'], p=s['Nearest convener'])}<br>"
                f"{t('police')}: {s['Nearest police station']}")
        is_sel = i == selected
        color = "#000000" if is_sel else (FATAL if s["fatal"] else "#B8860B")
        folium.Marker(
            [s["latitude"], s["longitude"]],
            icon=BeautifyIcon(icon_shape="marker", number=i + 1, border_color=color,
                              text_color=color, border_width=3 if is_sel else 2),
            tooltip=f"#{i + 1} {fmt_day(s['date'])} | {s['block']} | {outcome}",
            popup=folium.Popup(info, max_width=260, show=is_sel),
            z_index_offset=1000 if is_sel else 0,
        ).add_to(fg_r)
    fg_r.add_to(m)

    folium.LayerControl(collapsed=True).add_to(m)
    st_folium(m, height=600, use_container_width=True, returned_objects=[],
              key=f"map_{selected}_{LANG}_{st.session_state.get('map_reset', 0)}")
    st.button(t("reset_map"), on_click=reset_map, icon=":material/zoom_out_map:")
    st.caption(t("pins"))

# ---------------- Tables + charts ----------------
with st.expander(t("revised", n=new_days, k=len(revised))):
    st.caption(t("revised_help"))
    if len(revised):
        table(display_frame(revised, with_updated=True), key="revised_table", search=True,
              max_height=420)

left, right = st.columns(2)
with left:
    st.subheader(t("by_area"))
    st.bar_chart(shoot["Service area"].value_counts().reindex(areas, fill_value=0)
                 .rename(t("victims")), horizontal=True, color=GREEN)
with right:
    st.subheader(t("by_month"))
    by_month = shoot.set_index("date").resample("MS").size().rename(t("victims"))
    by_month.index = by_month.index.strftime("%Y-%m")
    st.bar_chart(by_month, color=GREEN)

# ---------------- Year-by-year trend ----------------
st.subheader(t("trend_title"))
try:
    hist = load_history(today.year - HISTORY_YEARS)
except Exception as e:
    hist = None
    st.warning(t("hist_error", e=e))

if hist is not None:
    hist = hist.copy()
    CL, RS, FT, NF = t("cluster"), t("rest"), t("fatal"), t("nonfatal")
    hpts = hist[["longitude", "latitude"]].values
    in_cluster = np.zeros(len(hist), bool)
    for b in boundaries:
        if b["name"] in areas:
            in_cluster |= Path(b["coords"]).contains_points(hpts)
    hist["Where"] = np.where(in_cluster, CL, RS)
    hist["Type"] = np.where(hist["victimization_primary"].eq("HOMICIDE"), FT, NF)
    hist["Year"] = hist["date"].dt.year

    same_period = st.toggle(t("same_period", d=fmt_day(today)), value=True,
                            help=t("same_period_help"), key="same_period")
    if same_period:
        md = hist["date"].dt.month * 100 + hist["date"].dt.day
        hist = hist[md <= today.month * 100 + today.day]

    years = list(range(today.year - HISTORY_YEARS, today.year + 1))
    labels = {y: str(y) for y in years}
    if not same_period:
        labels[today.year] = t("so_far", y=today.year)
    order = [labels[y] for y in years]
    pre_years = [y for y in years if y < PROGRAM_START]

    counts = (hist.groupby(["Where", "Year", "Type"]).size()
              .unstack("Type", fill_value=0)
              .reindex(pd.MultiIndex.from_product([[CL, RS], years], names=["Where", "Year"]),
                       fill_value=0)
              .reindex(columns=[FT, NF], fill_value=0))
    counts["Total"] = counts[FT] + counts[NF]
    counts = counts.reset_index()
    counts["Label"] = counts["Year"].map(labels)
    base = (counts[counts["Year"].isin(pre_years)].groupby("Where")["Total"].mean()
            .replace(0, np.nan))
    counts["Index"] = (counts["Total"] / counts["Where"].map(base) * 100).round(0)

    x_axis = alt.X("Label:O", sort=order, title=None,
                   axis=alt.Axis(labelAngle=0, labelAlign="center"),
                   scale=alt.Scale(paddingInner=0.2))
    # Dashed line at the end of 2023 = start of the program
    start_x = alt.X("Label:O", sort=order, bandPosition=1)
    program_line = (alt.Chart(pd.DataFrame({"Label": [labels[PROGRAM_START - 1]]}))
                    .mark_rule(color=GREEN, strokeDash=[6, 4], size=2).encode(x=start_x))
    program_text = (alt.Chart(pd.DataFrame({"Label": [labels[PROGRAM_START - 1]],
                                            "t": [t("program_starts")]}))
                    .mark_text(align="left", baseline="top", dx=12, dy=4, color=GREEN,
                               fontWeight="bold")
                    .encode(x=start_x, y=alt.value(0), text="t:N"))

    cl = counts[counts["Where"] == CL].melt(id_vars=["Label"], value_vars=[FT, NF],
                                            var_name="Type", value_name="Victims")
    bars = (alt.Chart(cl).mark_bar()
            .encode(x=x_axis,
                    y=alt.Y("Victims:Q", title=t("y_cluster")),
                    color=alt.Color("Type:N", scale=alt.Scale(domain=[FT, NF], range=[FATAL, GOLD]),
                                    legend=alt.Legend(orient="top", title=None)),
                    order=alt.Order("Type:N", sort="ascending"),
                    tooltip=["Label:N", "Type:N", "Victims:Q"]))
    area_colors = alt.Scale(domain=[CL, RS], range=[GREEN, GREY])
    lines = (alt.Chart(counts).mark_line(point=True)
             .encode(x=x_axis,
                     y=alt.Y("Index:Q", title=t("y_index", a=pre_years[0], b=pre_years[-1])),
                     color=alt.Color("Where:N", scale=area_colors,
                                     legend=alt.Legend(orient="top", title=None)),
                     tooltip=["Where:N", "Label:N", "Total:Q", "Index:Q"]))
    rule100 = (alt.Chart(pd.DataFrame({"y": [100]}))
               .mark_rule(strokeDash=[4, 4], color="#666").encode(y="y:Q"))

    # Straight-line trend for each period: before the program, and since it started.
    # In full-year mode the current (unfinished) year is left out of the trend.
    post_years = [y for y in years if y >= PROGRAM_START and (same_period or y < today.year)]
    periods = [(t("before", a=pre_years[0], b=pre_years[-1]), pre_years),
               (t("since_prog", a=post_years[0], b=post_years[-1]), post_years)]
    fits, slope_rows = [], []
    for where in [CL, RS]:
        c = counts[counts["Where"] == where].set_index("Year")
        for period, ys in periods:
            if len(ys) < 2:
                continue
            per_year, icpt = np.polyfit(ys, c.loc[ys, "Total"], 1)
            idx_per_year, idx_icpt = np.polyfit(ys, c.loc[ys, "Index"], 1)
            slope_rows.append({t("c_area"): where, t("c_period"): period,
                               t("c_per_year"): f"{per_year:+.0f}",
                               t("c_pct"): f"{idx_per_year:+.1f}%"})
            for y in (ys[0], ys[-1]):
                fits.append({"Where": where, "Period": period, "Label": labels[y],
                             "Fit": per_year * y + icpt, "Index fit": idx_per_year * y + idx_icpt})
    fits = pd.DataFrame(fits)
    trend_x = alt.X("Label:O", sort=order)
    bar_trend = (alt.Chart(fits[fits["Where"] == CL])
                 .mark_line(color=DARK_GREEN, strokeDash=[2, 3], strokeWidth=2.5)
                 .encode(x=trend_x, y="Fit:Q", detail="Period:N"))
    line_trend = (alt.Chart(fits).mark_line(strokeDash=[2, 3], strokeWidth=2, opacity=0.8)
                  .encode(x=trend_x, y="Index fit:Q", detail="Period:N",
                          color=alt.Color("Where:N", legend=None, scale=area_colors)))

    t1, t2 = st.columns(2)
    with t1:
        st.caption(t("cap_bars"))
        st.altair_chart(alt.layer(program_line, bars, bar_trend, program_text), width="stretch")
    with t2:
        st.caption(t("cap_index", a=pre_years[0], b=pre_years[-1]))
        st.altair_chart(alt.layer(program_line, rule100, lines, line_trend, program_text),
                        width="stretch")

    st.markdown(f"**{t('slope_title')}**")
    st.dataframe(pd.DataFrame(slope_rows), hide_index=True, width="stretch")

    st.caption(t("trend_note", p=PROGRAM_START, a=pre_years[0], b=pre_years[-1])
               + (t("trend_same", d=fmt_day(today)) if same_period else t("trend_full", y=today.year)))

st.subheader(t("who"))
a1, a2, a3 = st.columns(3)
with a1:
    st.caption(t("age"))
    st.bar_chart(shoot["Age group"].value_counts().sort_index().rename(t("victims")), color=GREEN)
with a2:
    st.caption(t("sex"))
    st.bar_chart(shoot["Sex"].value_counts().rename(t("victims")), color=GREEN)
with a3:
    st.caption(t("race"))
    st.bar_chart(shoot["Race"].value_counts().rename(t("victims")), horizontal=True, color=GREEN)

st.subheader(t("all"))
table(display_frame(shoot.sort_values("date", ascending=False)), key="all_table",
      search=True, max_height=520)

st.caption(t("footer"))

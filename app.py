import hashlib
import math
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any, Dict, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st


APP_TITLE = "DMonitor"
DEFAULT_TARGET_LOW = 70
DEFAULT_TARGET_HIGH = 180
DEFAULT_TIMEZONE = "Europe/Berlin"


st.set_page_config(page_title=APP_TITLE, page_icon="🩸", layout="wide")


# -----------------------------
# Configuration helpers
# -----------------------------

def cfg(key: str, default: str = "") -> str:
    """Read Streamlit secrets first, then environment variables."""
    try:
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.getenv(key, default)


def sha1_secret(secret: str) -> str:
    return hashlib.sha1(secret.encode("utf-8")).hexdigest()


def normalize_base_url(url: str) -> str:
    return url.strip().rstrip("/")


def api_headers(api_secret: str = "", token: str = "") -> Dict[str, str]:
    headers: Dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    elif api_secret:
        headers["api-secret"] = sha1_secret(api_secret.strip())
    return headers


def localize_df(df: pd.DataFrame, tz_name: str) -> pd.DataFrame:
    if df.empty or "timestamp" not in df:
        return df
    out = df.copy()
    ts = pd.to_datetime(out["timestamp"], utc=True, errors="coerce")
    out["timestamp_utc"] = ts
    out["timestamp_local"] = ts.dt.tz_convert(tz_name)
    return out


def display_time(ts: Any, tz_name: str) -> str:
    if pd.isna(ts):
        return "—"
    try:
        return pd.to_datetime(ts, utc=True).tz_convert(tz_name).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(ts)


# -----------------------------
# Source loading
# -----------------------------

@st.cache_data(ttl=30, show_spinner=False)
def fetch_json(base_url: str, path: str, params: Optional[Dict[str, Any]], api_secret: str, token: str) -> Any:
    url = f"{normalize_base_url(base_url)}{path}"
    response = requests.get(url, params=params or {}, headers=api_headers(api_secret, token), timeout=15)
    response.raise_for_status()
    return response.json()


def load_nightscout_entries(base_url: str, hours: int, api_secret: str, token: str) -> pd.DataFrame:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    params = {"count": 3000, "find[date][$gte]": int(since.timestamp() * 1000)}
    data = fetch_json(base_url, "/api/v1/entries/sgv.json", params, api_secret, token)
    df = pd.DataFrame(data)
    if df.empty:
        return df

    if "date" in df:
        df["timestamp"] = pd.to_datetime(df["date"], unit="ms", utc=True)
    elif "dateString" in df:
        df["timestamp"] = pd.to_datetime(df["dateString"], utc=True, errors="coerce")
    else:
        df["timestamp"] = pd.NaT

    df["sgv"] = pd.to_numeric(df.get("sgv"), errors="coerce")
    df["trend"] = df.get("direction", "")
    df["source"] = "nightscout"
    return df.dropna(subset=["timestamp", "sgv"]).sort_values("timestamp")


def load_nightscout_treatments(base_url: str, hours: int, api_secret: str, token: str) -> pd.DataFrame:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    params = {"count": 3000, "find[created_at][$gte]": since}
    try:
        data = fetch_json(base_url, "/api/v1/treatments.json", params, api_secret, token)
    except Exception:
        return pd.DataFrame()

    df = pd.DataFrame(data)
    if df.empty:
        return df

    df["timestamp"] = pd.to_datetime(df.get("created_at"), utc=True, errors="coerce")
    for col in ["carbs", "insulin"]:
        if col in df:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["timestamp"]).sort_values("timestamp")


def load_nightscout_status(base_url: str, api_secret: str, token: str) -> Dict[str, Any]:
    try:
        return fetch_json(base_url, "/api/v1/status.json", {}, api_secret, token)
    except Exception as exc:
        return {"status_error": str(exc)}


@st.cache_data(ttl=60, show_spinner=False)
def load_dexcom_share_entries(username: str, password: str, region: str, minutes: int) -> pd.DataFrame:
    try:
        from pydexcom import Dexcom
    except Exception as exc:
        raise RuntimeError("pydexcom is not installed. Run: pip install pydexcom") from exc

    dexcom = Dexcom(username=username.strip(), password=password, region=region)
    max_minutes = max(5, min(minutes, 1440))
    readings = []

    if hasattr(dexcom, "get_glucose_readings"):
        try:
            readings = dexcom.get_glucose_readings(minutes=max_minutes, max_count=288)
        except TypeError:
            readings = dexcom.get_glucose_readings(max_minutes, 288)
        except Exception:
            readings = []

    if not readings:
        current = dexcom.get_current_glucose_reading()
        readings = [current] if current else []

    rows = []
    for reading in readings:
        ts = getattr(reading, "datetime", None)
        rows.append({
            "timestamp": pd.to_datetime(ts, utc=True, errors="coerce"),
            "sgv": getattr(reading, "value", None) or getattr(reading, "mg_dl", None),
            "trend": getattr(reading, "trend_direction", None),
            "trend_arrow": getattr(reading, "trend_arrow", None),
            "source": "dexcom_share",
        })

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["sgv"] = pd.to_numeric(df["sgv"], errors="coerce")
    return df.dropna(subset=["timestamp", "sgv"]).sort_values("timestamp")


def demo_data(hours: int) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    timestamps = pd.date_range(now - timedelta(hours=hours), now, freq="5min")
    values = [125 + 25 * math.sin(i / 18) + 10 * math.sin(i / 7) for i in range(len(timestamps))]
    entries = pd.DataFrame({"timestamp": timestamps, "sgv": values, "trend": "", "source": "demo"})
    treatments = pd.DataFrame([
        {"timestamp": now - timedelta(hours=5), "eventType": "Meal Bolus", "carbs": 45, "insulin": 4.2, "notes": "Demo"},
        {"timestamp": now - timedelta(hours=2), "eventType": "Exercise", "carbs": None, "insulin": None, "notes": "Demo"},
    ])
    return entries, treatments, {"status": "demo"}


# -----------------------------
# Analytics
# -----------------------------

def glucose_stats(df: pd.DataFrame, low: int, high: int) -> Dict[str, Any]:
    if df.empty:
        return {}

    latest = df.iloc[-1]
    previous = df.iloc[-2] if len(df) > 1 else None
    values = df["sgv"].astype(float)
    avg = float(values.mean())
    sd = float(values.std()) if len(values) > 1 else 0.0
    cv = float((sd / avg) * 100) if avg else 0.0
    gmi = float(3.31 + 0.02392 * avg)

    return {
        "latest": float(latest["sgv"]),
        "latest_time": latest["timestamp"],
        "delta": float(latest["sgv"] - previous["sgv"]) if previous is not None else None,
        "tir": float(((values >= low) & (values <= high)).mean() * 100),
        "low_pct": float((values < low).mean() * 100),
        "very_low_pct": float((values < 54).mean() * 100),
        "high_pct": float((values > high).mean() * 100),
        "very_high_pct": float((values > 250).mean() * 100),
        "avg": avg,
        "sd": sd,
        "cv": cv,
        "gmi": gmi,
    }


def detect_data_gaps(df: pd.DataFrame, expected_minutes: int = 5, gap_multiplier: int = 3) -> pd.DataFrame:
    if df.empty or len(df) < 2:
        return pd.DataFrame()
    gaps = df[["timestamp"]].copy()
    gaps["previous"] = gaps["timestamp"].shift(1)
    gaps["gap_minutes"] = (gaps["timestamp"] - gaps["previous"]).dt.total_seconds() / 60
    return gaps[gaps["gap_minutes"] >= expected_minutes * gap_multiplier].dropna()


def predict_glucose(entries: pd.DataFrame, horizon_min: int) -> Optional[float]:
    """Simple linear projection from last 30 minutes. Not medical advice."""
    recent = entries.sort_values("timestamp").tail(7)
    if len(recent) < 3:
        return None
    x = (recent["timestamp"] - recent["timestamp"].min()).dt.total_seconds() / 60
    y = recent["sgv"].astype(float)
    try:
        slope, intercept = pd.Series(y).pipe(lambda s: __import__("numpy").polyfit(x, s, 1))
        future_x = float(x.max() + horizon_min)
        return float(slope * future_x + intercept)
    except Exception:
        return None


def risk_label(current: float, predicted_30: Optional[float], low: int, high: int) -> Tuple[str, str]:
    if predicted_30 is None:
        return "Unknown", "Not enough recent data for a short-term projection."
    if current < low or predicted_30 < low:
        return "Low-risk flag", "Projected or current glucose is below range. Confirm with approved CGM/medical guidance."
    if predicted_30 > high:
        return "High-risk flag", "Projected glucose is above range. Review context and confirm with approved guidance."
    return "In-range projection", "Short-term projection remains inside the selected target range."


def pattern_detection(entries: pd.DataFrame, low: int, high: int, tz_name: str) -> list[str]:
    if entries.empty:
        return []
    df = localize_df(entries, tz_name)
    df["hour"] = df["timestamp_local"].dt.hour
    messages = []

    overnight = df[(df["hour"] >= 0) & (df["hour"] < 6)]
    if not overnight.empty and (overnight["sgv"] < low).mean() >= 0.05:
        messages.append("Overnight lows appear in the selected window, especially between 00:00 and 06:00.")

    morning = df[(df["hour"] >= 6) & (df["hour"] < 10)]
    if not morning.empty and (morning["sgv"] > high).mean() >= 0.35:
        messages.append("Morning highs are common in the selected window.")

    evening = df[(df["hour"] >= 18) & (df["hour"] < 23)]
    if not evening.empty and evening["sgv"].std() >= 45:
        messages.append("Evening glucose variability is elevated.")

    gaps = detect_data_gaps(entries)
    if len(gaps) > 0:
        messages.append(f"{len(gaps)} data gap(s) detected; review connectivity and source reliability.")

    if not messages:
        messages.append("No strong low/high/time-of-day pattern detected in this window.")
    return messages


def build_report_text(entries: pd.DataFrame, treatments: pd.DataFrame, low: int, high: int, tz_name: str) -> str:
    stats = glucose_stats(entries, low, high)
    gaps = detect_data_gaps(entries)
    patterns = pattern_detection(entries, low, high, tz_name)
    start = display_time(entries["timestamp"].min(), tz_name)
    end = display_time(entries["timestamp"].max(), tz_name)

    lines = [
        "# DMonitor clinician-style summary",
        "",
        f"Period: {start} to {end}",
        "",
        "## Metrics",
        f"- Latest glucose: {stats['latest']:.0f} mg/dL at {display_time(stats['latest_time'], tz_name)}",
        f"- Average glucose: {stats['avg']:.0f} mg/dL",
        f"- Estimated GMI: {stats['gmi']:.1f}%",
        f"- Variability CV: {stats['cv']:.0f}%",
        f"- Time in range ({low}-{high} mg/dL): {stats['tir']:.0f}%",
        f"- Time below range: {stats['low_pct']:.0f}%",
        f"- Time above range: {stats['high_pct']:.0f}%",
        f"- Very low <54 mg/dL: {stats['very_low_pct']:.0f}%",
        f"- Very high >250 mg/dL: {stats['very_high_pct']:.0f}%",
        f"- Data gaps: {len(gaps)}",
        "",
        "## Patterns",
    ]
    lines.extend([f"- {p}" for p in patterns])
    lines.extend([
        "",
        "## Safety note",
        "This report is informational only. It is not diagnosis, treatment advice, dosing advice, or a medical-device output.",
    ])
    return "\n".join(lines)


# -----------------------------
# UI renderers
# -----------------------------

def render_glucose_chart(entries: pd.DataFrame, treatments: pd.DataFrame, low: int, high: int, tz_name: str) -> None:
    chart_df = localize_df(entries, tz_name)
    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=chart_df["timestamp_local"],
        y=chart_df["sgv"],
        mode="lines+markers",
        name="Glucose",
        hovertemplate="%{x}<br>%{y:.0f} mg/dL<extra></extra>",
    ))

    fig.add_hrect(y0=low, y1=high, opacity=0.12, line_width=0, annotation_text="Target range")

    if not treatments.empty:
        tdf = localize_df(treatments, tz_name)
        if "carbs" in tdf:
            carb_events = tdf[tdf["carbs"].fillna(0) > 0]
            if not carb_events.empty:
                fig.add_trace(go.Scatter(
                    x=carb_events["timestamp_local"],
                    y=[low - 10] * len(carb_events),
                    mode="markers",
                    name="Carbs",
                    marker_symbol="triangle-up",
                    marker_size=10,
                    text=carb_events["carbs"],
                    hovertemplate="Carbs: %{text} g<br>%{x}<extra></extra>",
                ))
        if "insulin" in tdf:
            insulin_events = tdf[tdf["insulin"].fillna(0) > 0]
            if not insulin_events.empty:
                fig.add_trace(go.Scatter(
                    x=insulin_events["timestamp_local"],
                    y=[high + 10] * len(insulin_events),
                    mode="markers",
                    name="Insulin",
                    marker_symbol="triangle-down",
                    marker_size=10,
                    text=insulin_events["insulin"],
                    hovertemplate="Insulin: %{text} U<br>%{x}<extra></extra>",
                ))

    fig.update_layout(
        height=520,
        margin=dict(l=20, r=20, t=35, b=20),
        yaxis_title="mg/dL",
        xaxis_title=f"Time ({tz_name})",
        hovermode="x unified",
        legend_orientation="h",
    )
    st.plotly_chart(fig, use_container_width=True)


def render_night_mode(entries: pd.DataFrame, low: int, high: int, tz_name: str) -> None:
    st.subheader("Night mode / short-term risk")
    stats = glucose_stats(entries, low, high)
    pred_30 = predict_glucose(entries, 30)
    pred_60 = predict_glucose(entries, 60)
    label, explanation = risk_label(stats["latest"], pred_30, low, high)

    a, b, c, d = st.columns(4)
    a.metric("Now", f"{stats['latest']:.0f} mg/dL")
    b.metric("30-min projection", "—" if pred_30 is None else f"{pred_30:.0f} mg/dL")
    c.metric("60-min projection", "—" if pred_60 is None else f"{pred_60:.0f} mg/dL")
    d.metric("Status", label)

    if "Low-risk" in label:
        st.error(explanation)
    elif "High-risk" in label:
        st.warning(explanation)
    else:
        st.success(explanation)

    st.caption("Projection uses a simple recent linear trend and is not dosing guidance.")


def render_insights(entries: pd.DataFrame, low: int, high: int, tz_name: str) -> None:
    stats = glucose_stats(entries, low, high)
    gaps = detect_data_gaps(entries)
    latest_age_min = (datetime.now(timezone.utc) - pd.to_datetime(stats["latest_time"], utc=True)).total_seconds() / 60

    st.subheader("Insights")
    i1, i2, i3, i4 = st.columns(4)
    i1.metric("Estimated GMI", f'{stats["gmi"]:.1f}%')
    i2.metric("Variability CV", f'{stats["cv"]:.0f}%')
    i3.metric("Data freshness", f"{latest_age_min:.0f} min")
    i4.metric("Data gaps", str(len(gaps)))

    for message in pattern_detection(entries, low, high, tz_name):
        st.info(message)

    if latest_age_min > 15:
        st.warning("Latest reading is older than 15 minutes; check phone internet, uploader, Dexcom Share, or Nightscout bridge.")
    if stats["very_low_pct"] > 0:
        st.warning("Very-low readings detected. Confirm with approved device guidance.")
    if stats["cv"] >= 36:
        st.warning("Glucose variability is elevated in this window.")


def render_caregiver_view(entries: pd.DataFrame, low: int, high: int, tz_name: str) -> None:
    stats = glucose_stats(entries, low, high)
    latest = stats["latest"]
    status = "IN RANGE" if low <= latest <= high else ("LOW" if latest < low else "HIGH")
    st.subheader("Caregiver view")
    st.markdown(f"## {latest:.0f} mg/dL — {status}")
    st.markdown(f"Last update: **{display_time(stats['latest_time'], tz_name)}**")
    st.markdown("Read-only summary for caregivers. Confirm values with the approved Dexcom/Nightscout source before acting.")


def render_event_logging() -> None:
    st.subheader("Local event log")
    st.caption("This lightweight log is stored only in this Streamlit session unless you add database storage later.")

    if "events" not in st.session_state:
        st.session_state.events = []

    with st.form("event_form", clear_on_submit=True):
        event_type = st.selectbox("Event type", ["Meal", "Insulin", "Exercise", "Illness", "Sensor change", "Note"])
        value = st.text_input("Value, e.g. 45g carbs or 3U")
        note = st.text_area("Note")
        submitted = st.form_submit_button("Add event")
        if submitted:
            st.session_state.events.append({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event_type": event_type,
                "value": value,
                "note": note,
            })
            st.success("Event added.")

    if st.session_state.events:
        st.dataframe(pd.DataFrame(st.session_state.events).sort_values("timestamp", ascending=False), use_container_width=True, hide_index=True)
        csv = pd.DataFrame(st.session_state.events).to_csv(index=False).encode("utf-8")
        st.download_button("Download event log CSV", csv, "dmonitor_event_log.csv", "text/csv")


def render_reliability_center(entries: pd.DataFrame, status: Dict[str, Any], source: str, tz_name: str) -> None:
    st.subheader("Reliability center")
    stats = glucose_stats(entries, 70, 180)
    gaps = detect_data_gaps(entries)
    latest_age_min = (datetime.now(timezone.utc) - pd.to_datetime(stats["latest_time"], utc=True)).total_seconds() / 60

    checks = [
        ("Data source", source),
        ("Last successful reading", display_time(stats["latest_time"], tz_name)),
        ("Reading age", f"{latest_age_min:.0f} minutes"),
        ("Connectivity gaps", str(len(gaps))),
        ("Credential storage", "Use Streamlit secrets or environment variables; DMonitor does not intentionally persist credentials."),
        ("Recommended hosting", "HTTPS, private repo, access control, and uptime checks."),
    ]
    st.table(pd.DataFrame(checks, columns=["Check", "Result"]))

    if len(gaps) > 0:
        gap_display = localize_df(gaps, tz_name)
        st.dataframe(gap_display[["previous", "timestamp", "gap_minutes"]], use_container_width=True, hide_index=True)

    with st.expander("Raw source status"):
        st.json(status)


def render_report(entries: pd.DataFrame, treatments: pd.DataFrame, low: int, high: int, tz_name: str) -> None:
    st.subheader("Clinician-style report")
    report = build_report_text(entries, treatments, low, high, tz_name)
    st.text_area("Report preview", report, height=420)
    st.download_button(
        "Download report as Markdown",
        report.encode("utf-8"),
        file_name="dmonitor_report.md",
        mime="text/markdown",
    )


def main() -> None:
    st.title("🩸 DMonitor")
    st.caption("Nightscout-compatible and Dexcom Share-compatible dashboard. Informational only; not for diagnosis, dosing, or emergencies.")

    with st.sidebar:
        st.header("Data source")
        source = st.radio("Source", ["Demo", "Nightscout API", "Dexcom Share / G7"], index=0)
        hours = st.slider("Time window", min_value=3, max_value=168, value=24, step=3)
        tz_name = st.text_input("Display timezone", value=cfg("DMONITOR_TIMEZONE", DEFAULT_TIMEZONE))
        low = st.number_input("Low threshold", value=int(cfg("DMONITOR_LOW", str(DEFAULT_TARGET_LOW))), min_value=40, max_value=120)
        high = st.number_input("High threshold", value=int(cfg("DMONITOR_HIGH", str(DEFAULT_TARGET_HIGH))), min_value=120, max_value=300)

        base_url = api_secret = token = ""
        dexcom_username = dexcom_password = ""
        dexcom_region = "ous"

        if source == "Nightscout API":
            base_url = st.text_input("Nightscout base URL", value=cfg("NIGHTSCOUT_URL"), placeholder="https://your-site.example")
            api_secret = st.text_input("API secret", value=cfg("NIGHTSCOUT_API_SECRET"), type="password")
            token = st.text_input("Access token", value=cfg("NIGHTSCOUT_TOKEN"), type="password")
        elif source == "Dexcom Share / G7":
            st.info("For international Dexcom accounts, select Outside US / International.")
            dexcom_username = st.text_input("Dexcom username/email/phone", value=cfg("DEXCOM_USERNAME"))
            dexcom_password = st.text_input("Dexcom password", value=cfg("DEXCOM_PASSWORD"), type="password")
            dexcom_region = st.selectbox(
                "Dexcom server region",
                options=["ous", "us", "jp"],
                format_func=lambda v: {"ous": "Outside US / International", "us": "United States", "jp": "Japan"}[v],
                index=0,
            )
            st.caption("Dexcom Share must be enabled in the Dexcom app and usually requires at least one follower.")

    if source == "Demo":
        entries, treatments, status = demo_data(hours)
    elif source == "Nightscout API":
        if not base_url:
            st.warning("Enter a Nightscout base URL.")
            st.stop()
        try:
            with st.spinner("Loading Nightscout data..."):
                entries = load_nightscout_entries(base_url, hours, api_secret, token)
                treatments = load_nightscout_treatments(base_url, hours, api_secret, token)
                status = load_nightscout_status(base_url, api_secret, token)
        except Exception as exc:
            st.error(f"Could not load Nightscout data: {exc}")
            st.stop()
    else:
        if not dexcom_username or not dexcom_password:
            st.warning("Enter Dexcom credentials. Prefer Streamlit secrets/environment variables for deployments.")
            st.stop()
        try:
            with st.spinner("Loading Dexcom Share data..."):
                entries = load_dexcom_share_entries(dexcom_username, dexcom_password, dexcom_region, hours * 60)
                treatments = pd.DataFrame()
                status = {"dexcom_region": dexcom_region, "source": "Dexcom Share"}
        except Exception as exc:
            st.error(f"Could not load Dexcom Share data: {exc}")
            st.stop()

    if entries.empty:
        st.warning("No glucose entries found in the selected window.")
        st.stop()

    entries = entries.sort_values("timestamp")
    stats = glucose_stats(entries, int(low), int(high))
    delta_label = f'{stats["delta"]:+.0f} mg/dL' if stats["delta"] is not None else "—"

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Latest", f'{stats["latest"]:.0f} mg/dL', delta_label)
    c2.metric("Average", f'{stats["avg"]:.0f} mg/dL')
    c3.metric("Time in range", f'{stats["tir"]:.0f}%')
    c4.metric("Low", f'{stats["low_pct"]:.0f}%')
    c5.metric("High", f'{stats["high_pct"]:.0f}%')

    render_glucose_chart(entries, treatments, int(low), int(high), tz_name)

    tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab8 = st.tabs([
        "Night mode", "Insights", "Caregiver", "Events", "Treatments", "Reliability", "Report", "Raw"
    ])

    with tab1:
        render_night_mode(entries, int(low), int(high), tz_name)
    with tab2:
        render_insights(entries, int(low), int(high), tz_name)
    with tab3:
        render_caregiver_view(entries, int(low), int(high), tz_name)
    with tab4:
        render_event_logging()
    with tab5:
        render_treatments_table = lambda t: st.info("No treatment events found.") if t.empty else st.dataframe(
            localize_df(t, tz_name).sort_values("timestamp", ascending=False),
            use_container_width=True,
            hide_index=True,
        )
        render_treatments_table(treatments)
    with tab6:
        render_reliability_center(entries, status, source, tz_name)
    with tab7:
        render_report(entries, treatments, int(low), int(high), tz_name)
    with tab8:
        display = localize_df(entries, tz_name).sort_values("timestamp", ascending=False)
        st.dataframe(display, use_container_width=True, hide_index=True)

    st.warning(
        "Safety note: DMonitor is an informational dashboard only. Always verify glucose values "
        "with approved devices and clinical guidance before making treatment decisions."
    )


if __name__ == "__main__":
    main()

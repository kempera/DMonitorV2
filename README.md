# DMonitor Streamlit v2

DMonitor is a clean-room Streamlit dashboard for Type 1 diabetes data visualization using either Nightscout-compatible APIs or Dexcom Share / Dexcom G7.

## New in v2

- Streamlit secrets + environment variable support
- Dexcom G7 via Dexcom Share, including international server mode `region="ous"`
- Timezone-aware display
- Night mode / short-term low-risk projection
- Insights and pattern detection
- Data freshness and reliability center
- Caregiver read-only view
- Local session event logging
- Clinician-style Markdown report export

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Deploy on Streamlit Cloud

1. Upload `app.py`, `requirements.txt`, and `README.md` to a private GitHub repo.
2. Create a new app on Streamlit Community Cloud.
3. Set main file path to `app.py`.
4. Add secrets in app settings.

Example secrets:

```toml
DEXCOM_USERNAME = "you@example.com"
DEXCOM_PASSWORD = "your-password"

NIGHTSCOUT_URL = "https://your-nightscout-site.example"
NIGHTSCOUT_API_SECRET = ""
NIGHTSCOUT_TOKEN = ""

DMONITOR_LOW = 70
DMONITOR_HIGH = 180
DMONITOR_TIMEZONE = "Europe/Berlin"
```

## Dexcom G7 international setup

In the app sidebar:

- Source: `Dexcom Share / G7`
- Dexcom server region: `Outside US / International`
- Enter Dexcom username/email/phone and password

Dexcom Share must be enabled in the Dexcom app and usually needs at least one follower configured.

## Safety note

DMonitor is informational only. It is not a medical device, not an alarm system, and not dosing or treatment advice.

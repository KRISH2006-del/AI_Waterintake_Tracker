# HydroPulse AI

HydroPulse AI is a hydration tracking application with a Streamlit dashboard, a FastAPI backend, and an installable mobile-friendly offline logger. Intake is stored in SQLite in milliliters. Users can set personal goals, view progress, and choose their preferred display unit and time zone.

## Table of Contents

- [Features](#features)
- [Quick Start](#quick-start)
  - [Run with Docker Compose](#run-with-docker-compose)
  - [Run locally](#run-locally)
- [Configuration](#configuration)
- [Android Health Connect companion](#android-health-connect-companion)
- [Offline Logger and Notifications](#offline-logger-and-notifications)
- [API](#api)
- [Tests](#tests)
- [Project Layout](#project-layout)

## Features

- Account registration, sign-in, and personal hydration goals
- Intake logging, editable date-based history with beverage/amount search and notes, daily progress, trends, and weekly insights
- Per-account light/dark appearance, larger text, and higher-contrast settings
- Hydration pacing guidance and optional AI coaching
- Email reminders with configurable schedules and quiet hours
- CSV import for Apple Health, Google Health, or other compatible exports
- Android companion app with read-only Health Connect hydration sync, including Samsung Health entries when shared by Samsung Health
- Private invite-code challenges that share display names and goal-progress percentages
- Account data export and password-confirmed account deletion
- Mobile PWA with an offline drink queue that syncs after reconnecting
- Background web push hydration reminders for subscribed PWA devices
- Authenticated API endpoints and interactive API documentation

> **Note:** Apple Health and Google Health exports are imported from CSV. The Android companion reads hydration records from Health Connect only after permission is granted and the user starts a sync. Samsung Health hydration can be imported through Health Connect only when Samsung Health makes those records available there; availability depends on the Samsung Health version and device. Background push requires HTTPS, browser permission, VAPID keys, outbound access to browser push services, and the reminder scheduler to be running.

## Quick Start

Once the application is running, open:

| Service | URL |
| --- | --- |
| Dashboard | <http://localhost:8501> |
| Mobile logger | <http://localhost:8000/mobile/> |
| API documentation | <http://localhost:8000/docs> |
| API health check | <http://localhost:8000/health> |

### Run with Docker Compose

Install and start Docker Desktop first, then open a terminal in the project directory.

Windows (PowerShell):

```powershell
Copy-Item .env.example .env
docker compose up --build
```

macOS / Linux:

```bash
cp .env.example .env
docker compose up --build
```

Stop the containers with `Ctrl+C`, or run `docker compose down` in another terminal. Docker Compose requires the Docker engine to be running; if it is unavailable, use the local Python setup below.

### Run locally

Python 3.12 is recommended. From the project directory, create and activate a virtual environment and install the dependencies.

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

macOS / Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Set a stable session-signing secret in `.env`. Generate a value with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Add the generated value to `.env` as `SESSION_SECRET=<generated-value>`. Keep `.env` private; it is excluded from Git.

Start the API and dashboard in separate terminals, with the virtual environment activated in each:

```bash
python -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

```bash
python -m streamlit run src/dashboard.py --server.address 127.0.0.1 --server.port 8501
```

Use the URLs listed above. Keep the API running to use the mobile logger.

## Configuration

The application reads configuration from `.env`:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | SQLite database location; defaults to `sqlite:///water_tracker.db` |
| `SESSION_SECRET` | Secret used to sign API session tokens; set a unique, persistent value |
| `OLLAMA_MODEL` | Ollama model for AI coaching; defaults to `qwen2.5:1.5b` |
| `SMTP_HOST`, `SMTP_PORT` | SMTP server settings for email reminders |
| `SMTP_USER`, `SMTP_PASSWORD` | SMTP credentials; leave unset if email reminders are not configured |
| `SMTP_FROM` | Sender address displayed on reminder emails |
| `SMTP_USE_TLS` | Whether to use TLS for SMTP |
| `PUBLIC_API_BASE_URL` | Public API base URL used by the dashboard's mobile-app link |
| `VAPID_PUBLIC_KEY` | Public Web Push application-server key; safe to expose to browsers |
| `VAPID_PRIVATE_KEY` | Private Web Push application-server key; keep secret and out of source control |
| `VAPID_CLAIMS_EMAIL` | Contact email included in Web Push authentication claims |

### AI coaching

AI coaching calculates intake progress in the application and asks the configured Ollama model for one natural, supportive sentence about logging. A validator rejects output containing quantities, medical or prescriptive language, or content outside the logging topic; rejected responses use deterministic progress text instead. The model never calculates totals or sets targets. These safeguards reduce hallucination risk but cannot guarantee that every generated sentence is correct. To enable it locally, install and start Ollama, then download the configured model:

```bash
ollama pull qwen2.5:1.5b
```

### Email reminders

Email reminders require a valid SMTP configuration and an email address on the user profile.

### Background push reminders

Background reminders are sent to PWA devices that have notification permission and an active push subscription. The server needs a persistent VAPID key pair, HTTPS for the mobile logger, and outbound network access to the browser's push service. Generate a key pair locally from the project root:

```powershell
python -m src.generate_vapid_keys
```

Copy the printed `VAPID_PUBLIC_KEY` and `VAPID_PRIVATE_KEY` values into the private `.env` file and set `VAPID_CLAIMS_EMAIL` to a contact address. Never commit or share the private key. Restart the API and dashboard after changing the environment. The dashboard process runs the reminder scheduler; keep it running alongside the API. Users can then sign in to the mobile logger and select **Enable background reminders**.

Push delivery is best-effort: browser vendors deliver via their own push services, and device power/network settings may delay notifications. Users can disable delivery by signing out of that device or revoking the site's notification permission.

## Android Health Connect companion

The native Android companion is in `android/`. It reads hydration records from Health Connect for the last 30 days and sends them to the signed-in HydroPulse account only when the user taps **Sync hydration from Health Connect**. To import Samsung Health water logs, connect Samsung Health to Health Connect and enable hydration/water sharing there if that option is available for your device and app version. Then grant HydroPulse permission to read hydration in Health Connect. Samsung Health entries are labeled in HydroPulse history when Health Connect identifies Samsung Health as their source.

The companion imports all available Health Connect hydration records, not only Samsung Health records. It requests read access to hydration only; it does not write records back to Health Connect or Samsung Health and does not run background sync. Samsung Health data will not appear if Samsung Health does not share hydration records with Health Connect. Repeated syncs skip records already imported.

Open the `android/` directory in Android Studio with JDK 17 and Android SDK 36 installed, then sync the Gradle project and run the `app` configuration on an Android device or emulator. The Android Health Connect app is built into Android 14 and later; Android 13 and earlier require the Health Connect app to be installed and updated.

The debug app defaults to `http://10.0.2.2:8000`, which reaches the host machine's API from the Android emulator. For emulator testing, run the API bound to all interfaces:

```bash
python -m uvicorn src.api:app --host 0.0.0.0 --port 8000
```

For a physical device, enter a HydroPulse server URL reachable from that device. Release builds require HTTPS. Health Connect access can be revoked at any time in Android Health Connect settings.

### Security notes

- Do not commit credentials.
- Do not expose the development server publicly.
- For deployment, configure HTTPS, a strong session secret, and production-appropriate network and database settings.

## Offline Logger and Notifications

1. Open the mobile logger once while online so the browser can cache the app shell and register its service worker.
2. Sign in while online at least once. Queued drinks are saved in that browser's local storage and sync when the API is reachable again.
3. Configure HTTPS and the server's VAPID keys as described above.
4. Sign in and select **Enable background reminders**. The browser asks for notification permission and registers its device.

When background push is not configured, reminders fall back to browser notifications only while the app is open and visible. For browser notifications and PWA installation, use `localhost` during development or serve the application over HTTPS.

## API

The API documentation is available at <http://localhost:8000/docs> when the API is running. User-specific routes require a bearer token obtained from `/auth/register` or `/auth/login`. The `/health` endpoint provides a basic service health check.

## Tests

Install the project dependencies, then run:

```bash
python -m pytest -q
```

## Project Layout

```text
android/             Native Android companion app for Health Connect hydration sync
src/                 Streamlit dashboard, FastAPI API, database, and coaching logic
static/mobile/       PWA files: app shell, styles, manifest, and service worker
tests/               Automated tests
Dockerfile           Container image definition
docker-compose.yml   Local container orchestration
requirements.txt     Python dependencies
```
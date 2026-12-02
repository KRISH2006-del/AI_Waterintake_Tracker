# HydroPulse AI

HydroPulse AI is a hydration tracking application with a Streamlit dashboard, a FastAPI backend, and an installable mobile-friendly offline logger. Intake is stored in SQLite in milliliters; users can set personal goals, view progress, and choose their preferred display unit and time zone.

## Features

- Account registration, sign-in, and personal hydration goals
- Intake logging, editable history, daily progress, trends, and weekly insights
- Hydration pacing guidance and optional AI coaching
- Email reminders with configurable schedules and quiet hours
- CSV import for Apple Health, Google Health, or other compatible exports
- Private invite-code challenges that share display names and goal-progress percentages
- Account data export and password-confirmed account deletion
- Mobile PWA with an offline drink queue that syncs after reconnecting
- Browser hydration notifications while the app is open and visible
- Authenticated API endpoints and interactive API documentation

The health import uses CSV files; it does not connect directly to Apple or Google accounts. Browser notifications require permission and do not run in the background.

## Run with Docker Compose

Install and start Docker Desktop first, then open a terminal in the project directory:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Open:

- Dashboard: <http://localhost:8501>
- Mobile logger: <http://localhost:8000/mobile/>
- API documentation: <http://localhost:8000/docs>
- API health check: <http://localhost:8000/health>

Stop the containers with `Ctrl+C`, or run `docker compose down` in another terminal. Docker Compose requires the Docker engine to be running; if Docker is unavailable, use the local Python setup below.

## Run locally on Windows

Python 3.12 is recommended. From the project directory, create and activate a virtual environment and install the dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set a stable session-signing secret in `.env`. Generate a value with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Add the generated value to `.env` as `SESSION_SECRET=<generated-value>`. Keep `.env` private; it is excluded from Git.

Start the API and dashboard in separate terminals, with the virtual environment activated in each:

```powershell
python -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

```powershell
python -m streamlit run src/dashboard.py --server.address 127.0.0.1 --server.port 8501
```

Use the same URLs listed in the Docker section. Keep the API running to use the mobile logger.

## Optional configuration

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

AI coaching attempts to use the configured Ollama model and falls back to built-in guidance if Ollama is unavailable. To enable Ollama locally, install and start Ollama, then download the configured model (for example, `ollama pull qwen2.5:1.5b`).

Email reminders require a valid SMTP configuration and an email address on the user profile. Do not commit credentials or expose the development server publicly. For deployment, configure HTTPS, a strong session secret, and production-appropriate network and database settings.

## Offline logger and notifications

Open the mobile logger once while online so the browser can cache the app shell and register its service worker. Sign in while online at least once; queued drinks are saved in that browser's local storage and sync when the API is reachable again. Keep the page open and visible to receive browser reminders. Grant notification permission for the site in the browser. Background push notifications are not implemented.

For browser notifications and PWA installation, use `localhost` during development or serve the application over HTTPS. Browsers may block notifications until permission is explicitly granted.

## API

The API documentation is available at <http://localhost:8000/docs> when the API is running. User-specific routes require a bearer token obtained from `/auth/register` or `/auth/login`. The `/health` endpoint provides a basic service health check.

## Tests

Install the project dependencies, then run:

```powershell
python -m pytest -q
```

## Project layout

```text
src/                 Streamlit dashboard, FastAPI API, database, and coaching logic
static/mobile/       PWA files: app shell, styles, manifest, and service worker
tests/               Automated tests
Dockerfile           Container image definition
docker-compose.yml   Local container orchestration
requirements.txt     Python dependencies
```

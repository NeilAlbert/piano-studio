# Piano Studio (Django)

Rebuild of `../piano-booking-php` on Django 5.2 LTS. See `../piano-booking-php/DJANGO_MIGRATION_PLAN.md` for the full plan. **Current state: Phase 0 (skeleton).**

## Run locally (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py createsuperuser
.venv\Scripts\python manage.py runserver
```

Open http://127.0.0.1:8000/ for the site and http://127.0.0.1:8000/admin/ for the admin. Local dev uses SQLite unless `DATABASE_URL` is set (see `.env.example`). CI and production use PostgreSQL 16, which later phases require (the overlapping-booking constraint).

## Checks

```powershell
.venv\Scripts\pytest
.venv\Scripts\ruff check .
```

CI (`.github/workflows/ci.yml`) runs lint, a missing-migrations check, tests on Postgres, `check --deploy` with production settings, and `pip-audit`.

## Layout

| Path | What |
|---|---|
| `config/settings/` | `base.py` (shared), `dev.py` (local), `prod.py` (HTTPS, secure cookies, HSTS) |
| `accounts/` | Custom `User`: email login, `role` (student / parent / instructor / admin) |
| `core/` | Home page and `/healthz` (database check for the host) |
| `templates/`, `static/` | Base layout. `styles.css` is copied from the PHP site |
| `render.yaml` | Render Blueprint for staging (web service + Postgres), not deployed yet |

## Settings by environment

| Variable | Required in prod | Notes |
|---|---|---|
| `DJANGO_SETTINGS_MODULE` | yes | `config.settings.prod` |
| `DJANGO_SECRET_KEY` | yes | Render generates it |
| `DJANGO_ALLOWED_HOSTS` | yes | comma-separated |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | yes | e.g. `https://yourdomain` |
| `DATABASE_URL` | yes | Postgres connection string |
| `STUDIO_TIME_ZONE` | no | default `Africa/Accra` |
| `SECURE_HSTS_SECONDS` | no | default 3600; raise to 31536000 once the domain is stable |

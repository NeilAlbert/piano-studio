# Piano Studio (Django)

Rebuild of `../piano-booking-php` on Django 5.2 LTS. See `../piano-booking-php/DJANGO_MIGRATION_PLAN.md` for the full plan. **Current state: Phases 0–5 done** (skeleton, accounts & roles, catalog & public pages, scheduling, bookings, Paystack payments).

## Run locally (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py seed_studio        # demo programs, prices, FAQs, testimonials
.venv\Scripts\python manage.py createsuperuser
.venv\Scripts\python manage.py runserver
```

Open http://127.0.0.1:8000/ for the site and http://127.0.0.1:8000/admin/ for the admin. Local dev uses SQLite unless `DATABASE_URL` is set (see `.env.example`). CI and production use PostgreSQL 16, which later phases require (the overlapping-booking constraint).

## Scheduled jobs

| Command | How often | What |
|---|---|---|
| `python manage.py release_expired_holds` | every 5 minutes | Frees time slots held by online bookings that weren't paid in time (bookings also do this themselves) |
| `python manage.py reconcile_payments` | every 15 minutes | Re-checks recent pending payments with Paystack in case a webhook was missed |

## Paystack

1. Set `PAYSTACK_SECRET_KEY` (start with a test key, `sk_test_…`). Without it, online payment is switched off and the site says so.
2. In the Paystack dashboard → Settings → API Keys & Webhooks, set the webhook URL to `https://YOURDOMAIN/payments/webhook/`. The callback URL is sent with each payment automatically.
3. Currency comes from Site settings (default GHS) and must be enabled on your Paystack account.

Refunds: cancelling a paid lesson creates a refund **request**. In the admin (Billing → Refunds), choose *Send through Paystack* to return the money, or *Mark as refunded by hand* if you paid it back another way.

## Checks

```powershell
.venv\Scripts\pytest
.venv\Scripts\ruff check .
```

To run the tests on PostgreSQL locally, point `DATABASE_URL` at any Postgres 16+ server, e.g. `postgres://user@localhost:5432/piano_studio`. One test (the database's no-overlapping-lessons rule) only runs on PostgreSQL.

CI (`.github/workflows/ci.yml`) runs lint, a missing-migrations check, tests on Postgres, `check --deploy` with production settings, and `pip-audit`.

## Layout

| Path | What |
|---|---|
| `config/settings/` | `base.py` (shared), `dev.py` (local), `prod.py` (HTTPS, secure cookies, HSTS) |
| `accounts/` | Custom `User` (email login, role), `Profile`, sign-up form, role routing, legacy PHP password hasher |
| `catalog/` | `Program`, `LessonType`, `Package` |
| `content/` | Public pages, `SiteSettings` (single row), testimonials, FAQs, contact messages, `seed_studio` command |
| `scheduling/` | Weekly `AvailabilityRule`s, date `AvailabilityException`s, the free-slot engine (`slots.py`), instructor availability page, `/slots/` fragment |
| `students/` | `Student` (adult's own profile or a child), parent links, private instructor notes, children pages |
| `bookings/` | `Booking`, `BookingSeries`, all booking rules in `services.py`, booking/list/detail/move/cancel pages, instructor bookings list |
| `billing/` | Packages and credits (`credits.py`), Paystack client (`paystack.py`), checkout/verify/fulfil/refunds (`payments.py`), webhook, receipts, payment history |
| `core/` | `/healthz`, rate-limit helper, template context |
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
| `TRUSTED_PROXY_COUNT` | yes | proxies in front of the app (Render: 1), so rate limits see real client IPs |
| `PAYSTACK_SECRET_KEY` | for online payment | `sk_test_…` on staging, `sk_live_…` only in production |
| `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | for real email | without them, emails are written to the service log |

Accounts: sign-up needs email verification. Signing up as student or parent is self-service; instructor and admin roles are set by an admin. The Admin role gets full Django admin access. Users imported from the PHP site keep their passwords (see `accounts/hashers.py`).

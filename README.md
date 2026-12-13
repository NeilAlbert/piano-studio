# Piano Studio (Django)

Rebuild of `../piano-booking-php` on Django 5.2 LTS. See `../piano-booking-php/DJANGO_MIGRATION_PLAN.md` for the full plan. **Current state: Phases 0–7 done** (skeleton, accounts & roles, catalog & public pages, scheduling, bookings, Paystack payments, email notifications, dashboards). Next: Phase 8, importing data from the PHP site.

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

Run `python manage.py run_scheduled_jobs` every 5 minutes (one cron job; `render.yaml` sets it up). It runs:

| Command | What |
|---|---|
| `release_expired_holds` | Frees time slots held by online bookings that weren't paid in time |
| `reconcile_payments` | Re-checks recent pending payments with Paystack in case a webhook was missed |
| `send_reminders` | Emails a reminder before each confirmed lesson (hours set in Site settings, default 24) |
| `process_notifications` | Sends queued emails and retries failed ones (up to 5 tries, with growing gaps) |

## Email

Emails go out straight after the booking/payment change that caused them, through the outbox (Admin → Notifications shows every email and lets you retry). Families get: confirmation, "please pay" for online bookings, cancellation, moved lesson, released hold, payment receipt, refund sent, and reminders. The instructor gets new bookings and family cancellations/moves; admins get refund requests; the studio contact address gets website messages.

Production: set `EMAIL_PROVIDER=brevo`, `BREVO_API_KEY`, and `DEFAULT_FROM_EMAIL` (an address verified in Brevo, ideally on your own domain with SPF/DKIM set up). `EMAIL_PROVIDER=smtp` with `EMAIL_HOST` etc. also works. Without a provider, emails are written to the log.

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
| `notifications/` | Email outbox with retries (`outbox.py`), who-gets-what (`events.py`), reminders, templates in `templates/notifications/email/` |
| `dashboards/` | Family and instructor dashboards, month/week calendar, instructor students + private notes, payments overview |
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
| `SITE_URL` | yes | public address used for links in emails, e.g. `https://yourdomain` |
| `EMAIL_PROVIDER` | for real email | `brevo` (then `BREVO_API_KEY`) or `smtp` (then `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`) |
| `DEFAULT_FROM_EMAIL` | for real email | sender address, verified with your provider |

Roles and the admin site: the **Admin** role has full access. The **Instructor** role (see `accounts/roles.py`) can use the admin to manage lesson types, prices, packages, availability, students, notes, FAQs, testimonials and site settings, and can *view* payments and refunds; sending refunds and activating packages are admin-only.

Accounts: sign-up needs email verification. Signing up as student or parent is self-service; instructor and admin roles are set by an admin. The Admin role gets full Django admin access. Users imported from the PHP site keep their passwords (see `accounts/hashers.py`).

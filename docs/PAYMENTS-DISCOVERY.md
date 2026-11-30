# Payments and security pipeline — discovery report

Inspected on branch `feat/finish-frontend` (local working branch `feat/payments-security`),
commit `36fdf41`. No application code was changed for this report.

**Important:** the repository is further along than the task brief assumed. The brief
quotes 189 backend / 127 frontend tests; the current checkout has **247 backend tests
passing + 1 skipped** (the row-lock concurrency test needs Postgres) and **148 frontend
tests passing across 33 files**. There is already a `payments` Django app with a working
sandbox-oriented payment flow. The work below therefore extends the existing design
instead of creating a parallel one.

## 1. Stack and settings

| Item | Found |
| --- | --- |
| Backend | Django **5.2.19**, Python **3.14** pinned locally/CI/production (local venv 3.14.4), Django REST Framework **3.18.3**, drf-spectacular, django-filter |
| Frontend | React + TypeScript + Vite, React Query, Tailwind, Vitest, Playwright |
| Database | **Postgres 16** in CI/staging/production; SQLite opt-in for local dev/test (`USE_SQLITE=true`) |
| Settings | Split package `backend/config/settings/{base,dev,test,staging,prod}.py`, `django-environ` reads `/.env` or `/backend/.env` |
| Requirements | `backend/requirements.txt` pins Django, DRF, django-q2, django-environ, django-ratelimit, cors-headers, requests, Pillow, qrcode, psycopg, whitenoise, gunicorn; `requirements-dev.txt` adds pytest/pytest-django |
| Secret handling | `.env` is git-ignored; `.env.example` and `.env.staging.example` contain placeholders only; prod refuses to start on default `SECRET_KEY`, empty `ALLOWED_HOSTS`, unverified hotel claims or payment simulation flags |
| Background jobs | **django-q2 1.11.1** with its ORM broker (`Q_CLUSTER`, `qcluster` worker), no Celery/Redis/cron; schedules installed by `manage.py setup_schedules` |
| Tests | `pytest` + `pytest-django`, `pytest.ini` uses `config.settings.test`, `backend/conftest.py` fixtures; Vitest + Playwright on the frontend; CI on GitHub Actions with Postgres 16 |

Security already present: HTTPS/HSTS/secure cookie settings (prod), strict `ALLOWED_HOSTS`
and CORS/CSRF allowlists, report-only CSP, `X-Request-ID`, JSON safe logging with
redaction, optional Sentry hook, health endpoint, twelve-character minimum password
policy, DRF scoped throttles, honeypot/form timing anti-spam, consent records, retention
command, and read-only audit/admin models. CSP enforcement is deliberately report-only
pending violation review. `django-axes`, django-otp, gitleaks, CodeQL, Dependabot,
bandit and pip-audit are **not** present.

## 2. Domain models, pricing and availability

### Bookings and inventory

- `apps.bookings.models.Booking`: unique short `reference` (`WP-XXXXXX`), unique optional
  `client_request_id`, FKs to `RoomType`, `RatePlan`, `MealPlan` and an assigned
  numbered `Room`; guest/contact/language fields; status, `hold_expires_at`,
  confirmed/cancelled/expired timestamps; server-computed `accommodation_total`,
  `meal_total`, `discount_total`, `total` and `price_breakdown`; cancellation cutoff.
- `BookingStatus`: `held`, `pending_payment`, `pending_confirmation`, `confirmed`,
  `declined`, `cancelled`, `expired`. `apps/bookings/state.py::transition_booking()` is
  the single writer, writes `BookingStatusEvent` and `AuditLog`, and releases the room on
  terminal states.
- `apps.rooms.models`: `RoomType` (`total_rooms`, `website_allotment`), `Room`
  (globally unique physical number, free/occupied), `RoomBlock`. There is **no**
  `RoomAvailability` table; availability is calculated on demand.
- `apps.bookings.services.availability.available_rooms()` intersects nightly inventory,
  assigned rooms, front-desk-occupied rooms and blocks. Held/pending-payment bookings
  reserve inventory only while `hold_expires_at > now`; paid/confirmed bookings always do.
- `apps.bookings.services.bookings.create_booking()` runs in `transaction.atomic()`,
  locks the `RoomType` with `select_for_update()`, rechecks availability, assigns a free
  numbered room, and sets a 15-minute hold. `expire_stale_holds()` expires stale holds
  every five minutes via django-q2. A Postgres-only concurrency test asserts that eight
  simultaneous attempts to book the last room yield exactly one booking.
- Public responses expose room *categories* only; tests assert no room number or physical
  inventory count leaks.

### Pricing

`apps/bookings/services/pricing.py::calculate_quote()` is the only server-side price
source. It applies per-night weekday/weekend rates, inclusive `Season` overrides by
priority, `LongStayDiscount` against accommodation, board supplements
(`MealPlan.supplement_per_room_per_night` + `extra_person_per_night` for guests beyond
one, i.e. KES 1,500/night/extra guest), and tax from `HotelSetting`. Totals are rounded
to whole KES. `BookingCreateSerializer` accepts a quote description plus guest details
but **not a client price**; `create_booking()` recomputes and stores the authoritative
amounts. Gym day passes use `HotelSetting.gym_day_pass_price` (KES 500). Restaurant and
coffee shop are walk-in only; conference enquiries are quotation-only; neither has
payments. Gym memberships are out of scope.

### Facilities

`apps.facilities.models` contains `TableBooking`, `ConferenceEnquiry`,
`ConferenceBlock`, `GymDayPass` (unique `reference`, UUID `qr_token`, status, amount,
`payment_method`, `payment_reference`) and `GymMembershipEnquiry`. Gym passes in
`pending_payment`/`pending_confirmation` count against capacity indefinitely — there is
no gym hold expiry today.

## 3. API, frontend and authentication

- API is DRF under `/api/v1/`, with explicit serializer `Meta.fields` (no `__all__`),
  viewsets for staff resources and APIViews for public actions; OpenAPI schema in
  `backend/openapi.yaml` generates `frontend/src/lib/api-schema.d.ts`.
- The React frontend uses a typed fetch client and React Query hooks
  (`frontend/src/lib/api/{client,endpoints,types}.ts`, `lib/query/hooks.ts`). Guest
  journeys are `BookingPage.tsx` and `GymPage.tsx`; `DashboardPage.tsx` is the staff UI.
- Auth is **Django session authentication only** (no JWT). Public endpoints use
  `AllowAny`; staff endpoints use role checks. `apps.accounts.models.User` extends
  `AbstractUser` with a `role` field: `director`, `data_manager`, `front_desk`,
  `marketing`, `ict_admin`. There are no populated Django `auth.Group` objects;
  `apps.accounts.permissions` implements `IsHotelStaff`, `CanManageBookings`,
  `CanManageInventory`, `CanManageFacilities`, `CanManageContent`,
  `CanExportGuestData`, `CanManageSystem`. Roles are also exposed as capability flags.
  Staff accounts are provisioned by `create_staff_from_csv` with unusable passwords.
- `payment`, `lookup`, `booking`, `hold`, `enquiry`, `newsletter` and `login` throttle
  scopes exist. `hold` is defined but unused; webhooks are currently unthrottled.

## 4. Notifications and jobs

- `apps.notifications.services` sends templated plain-text EN/SW emails and SMS through
  `StubSmsProvider` or Africa's Talking, recording every attempt in `NotificationLog`.
  Templates include booking confirmation/cancellation/reminder, table and conference
  updates, gym day pass, `staff_new_booking`, `staff_payment_review` and
  `frontdesk_escalation`.
- django-q2 schedules: `expire_stale_holds` (5 min), `escalate_overdue_items` (1 min),
  `send_arrival_reminders` (daily), `send_facility_reminders` (daily). No payment
  polling or notification retry job exists yet. `apply_retention` is intentionally
  manual/dry-run by default.

## 5. Existing payment implementation

`backend/apps/payments/`:

- `Payment`: purpose (`room_booking` / `gym_day_pass`), nullable booking/gym FKs,
  amount, currency, provider (`mpesa`/`card`/`bank_transfer`), status (`initiated`,
  `pending`, `succeeded`, `failed`, `cancelled`, `refunded`), phone, provider references,
  unique `idempotency_key`, sanitised `raw_request`/`raw_response`, `redirect_url`,
  review flags, paid/refunded timestamps. `PaymentWebhookEvent` deduplicates callbacks
  by `(provider, event_id)`. Public reference is `PAY-XXXXXXXX`, not a UUID.
- `providers/base.py` defines `ProviderResult` and an initiate/instructions interface;
  `providers/mpesa.py` implements Daraja OAuth, STK Push and sandbox simulation;
  `providers/card.py` contains the card **stub** and `BankTransferProvider`.
- `services.py` has a small `PROVIDERS` map and `get_provider()`,
  `initiate_booking_payment()`, `initiate_gym_payment()`, `complete_payment()` (locks
  the Payment row, idempotent for terminal states, transitions the booking, confirms gym
  passes), and M-Pesa/card callback processors with amount validation, redaction and
  replay protection. No refund, provider query, or unified transition function exists.
- Views expose methods, booking/gym initiation, payment detail, sandbox completion,
  CSRF-exempt secret-protected M-Pesa/card webhooks. The M-Pesa webhook supports an
  `X-Callback-Secret` header or `?secret=` plus an optional Safaricom IP allow-list; the
  card webhook uses a shared secret but **no gateway signature**. There is no card return
  handler, no C2B endpoints, no bank proof upload, and no refund route.
- `apps/integrations` already provides role-gated JSON/CSV payment reports grouped by
  method/status, with masked phones and CSV formula escaping; `apps.frontdesk.services`
  lets front desk mark bank transfers received and undo within a short window.
- Payment-specific `AuditLog` entries are **not** written; `PaymentAdmin` allows editing
  status/failure fields even though financial records should be read-only.
- Production guards force sandbox/simulation off and require callback secrets; no live
  credentials exist and the launch checklist correctly blocks launch on them.

Frontend checkout already offers M-Pesa/card/bank, a KES price breakdown, a 15-minute
hold countdown, M-Pesa phone validation, three-second polling, retry states and EN/SW
strings. `redirect_url` is present in the API contract but unused; gym day passes do not
yet call the online-payment endpoint. Card number/CVV translation keys exist but no card
fields are rendered, which is correct for SAQ A.

## 6. Gaps to close in this work

1. `PaymentEvent` append-only audit trail, `Refund` model/service, server-calculated
   refund amounts, UUID public IDs, and one idempotent `services.transition()`.
2. Unique `(provider, provider_reference)` constraint, locked transitions, and payment
   audit entries for initiation, completion, failure, manual confirmation and refund.
3. M-Pesa STK Query polling job, C2B validation/confirmation, secret callback path,
   structured failure-code handling and late-callback/refund review.
4. A real Pesapal-shaped hosted-checkout provider behind the interface with signed IPN,
   server-side status verification, return handler, sandbox-only defaults and refund
   hook; invalid signatures logged as security events.
5. Bank proof-of-payment upload with type/size validation and a one-click audited staff
   confirmation that requires a bank reference or amount; Equity Jenga hook point only.
6. Frontend card redirect/return handling, gym M-Pesa purchase, receipt/consent links,
   simple staff review queue and EN/SW strings.
7. Security QA: role-IDOR-CSRF-callback abuse tests, payment coverage ≥85%, CI jobs for
   bandit/pip-audit/gitleaks/CodeQL/npm audit, Dependabot, `check --deploy` and
   `makemigrations --check`, plus updated SECURITY/go-live/decisions/checklist docs.

## 7. Smallest reasonable assumptions (to be expanded in `docs/DECISIONS.md`)

- Keep existing short `Booking.reference` and `Payment.reference` for backward
  compatibility; add a UUID `public_id` to `Payment` and prefer it on new endpoints.
- Keep existing `Payment.Status` values and add `expired`, `cancelled`,
  `partially_refunded` rather than renaming statuses used by the frontend and tests.
- django-q2 remains the scheduler; no Celery/Redis is introduced.
- Card provider defaults to the existing stub so no environment can call a live gateway
  accidentally. Real Pesapal calls require explicit config and are mocked in tests.
- HotelPlus stays manual CSV only; no API integration.
- eTIMS/KRA invoice fields remain a TODO pending hotel confirmation.

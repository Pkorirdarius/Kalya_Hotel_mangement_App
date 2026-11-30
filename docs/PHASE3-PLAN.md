# Phase 3 plan — hosted card checkout (inspection notes)

This plan was written before coding. It is based on a direct read of
`apps/payments/{providers/base.py,providers/card.py,providers/mpesa.py,services.py,views.py,urls.py,refunds.py,transitions.py,models.py,production.py}`.
No new framework, backend or hotel/pricing data is involved.

## Existing building blocks

- `transition()` is the only writer of payment status. It locks the row
  (`select_for_update`), rejects illegal transitions, refuses to overwrite money
  fields, checks `(provider, provider_reference)` uniqueness and writes an
  append-only `PaymentEvent` plus `AuditLog`.
- `complete_payment()` already normalises success/failure, makes a late success
  a staff-review case, and moves the booking to `pending_confirmation`.
- `PaymentWebhookEvent(provider, event_id)` is the dedupe key for callbacks.
- `Payment.public_id` is a UUID; the short `Payment.reference` remains for
  existing guest links and bank instructions.
- `PaymentEvent.EventType.SECURITY_EVENT` / `record_security_event()` already
  write sanitized audit entries for forged or mismatched callbacks.
- `get_provider()` selects an adapter from `CARD_GATEWAY`; production already
  refuses to start when card payments are enabled with the `stub` gateway.
- `request_provider_refund()` calls the adapter only when it is safe to do so,
  and otherwise leaves the refund in the finance queue.
- `setup_schedules` installs recurring django-q2 jobs; the STK Query job is the
  pattern for a card status fallback job.

## Implementation order

1. Settings + `.env.example`: add card gateway URLs, credentials, IPN id, return
   and cancel URLs, HMAC secret, refund flag and query limits. Names only; no
   values or live URLs. Keep `CARD_GATEWAY=stub` as the local/CI default.
2. `providers/pesapal.py`: one isolated module for token, IPN registration,
   order submission, transaction status and refund. Endpoints and response field
   names are module constants; only configuration comes from settings. No card
   data leaves the browser: the hosted gateway collects it.
3. `apps/payments/card.py`: server-side verification shared by IPN, return,
   cancel and the fallback job. It re-queries the gateway, then checks the order
   reference, amount and KES currency against the `Payment` row **before**
   calling `transition()`. Mismatches, unknown references and late payments are
   flagged for staff; an IPN that claims success while the status API says
   pending/failed never confirms the payment.
4. Views/URLs: signed IPN endpoint (secret path segment/header + HMAC with
   `hmac.compare_digest`), public UUID-based detail/return/cancel endpoints with
   existing guest contact verification or staff role checks, and a dedicated
   throttle scope for callbacks. Generic error responses; details go only to
   the audit log.
5. Fallback job in `setup_schedules`: bounded attempts, provider outages leave
   the payment pending and flagged, never failed.
6. Refund hook: provider API refund only when `CARD_REFUNDS_VIA_API=true` and a
   real gateway is configured; otherwise finance queue. A server-computed
   cancellation amount helper encodes the 24-hour / 50% / no-show policy.
7. Frontend: hosted redirect from checkout, accessible EN/SW payment processing,
   success, failed/cancelled and unknown-status pages that poll the UUID status
   endpoint and never mark a payment paid themselves.
8. Tests (all HTTP mocked), openapi/type regeneration, full verification, then
   one Phase 3 commit.

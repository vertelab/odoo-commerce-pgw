# POS Revolut Accounting

Books Revolut terminal fees and payouts in Odoo 18 on top of `pos_revolut`
(18.0, commit `94a029b`). Does not modify upstream `pos_revolut`.

## Configuration

On the Revolut payment method (`Point of Sale → Configuration → Payment Methods`):

| Field | Purpose | BAS example |
|---|---|---|
| `revolut_fee_account_id` | Revolut acquiring fee (VAT-free cost) | 6570 Bankkostnader / 6040 Kontokortsavgifter |
| `revolut_fx_fee_account_id` | Optional separate FX fee account | 6570 |
| `revolut_clearing_account_id` | Revolut clearing account (fees credited, payouts debited) | 1686 Fordran kortinlösen |
| `revolut_payout_journal_id` | Bank journal for `external_bank_account` payouts | 1930 Företagskonto |

The fee is booked as a separate VAT-free cost line on the POS payment entry
(gross sales principle, ML 10 kap. 33 §). A payout is booked as its own entry:
D destination / K clearing.

## Webhook

URL: `https://<host>/pos_revolut_accounting/webhook` (POST).

Signature verification: `Revolut-Signature` (v1) + `Revolut-Request-Timestamp`,
`payload_to_sign = v1.{timestamp}.{raw_payload}`, HMAC-SHA256.

Signing secret, in priority order:

1. Environment variable `ODOO_REVOLUT_WEBHOOK_SECRET` (0600 env file).
2. `[options]` key `revolut_webhook_secret` in `/etc/odoo/odoo.conf`.

Register the webhook for `PAYOUT_INITIATED`, `PAYOUT_COMPLETED`,
`PAYOUT_FAILED` in Revolut Merchant API (`POST /api/webhooks`).

## Manual poll (fallback)

`Point of Sale → Revolut Payouts → Poll` (wizard `pos.revolut.payout.poll`)
fetches `/api/payouts` for a period and books missing payouts. Uses the same
`payout_id` dedup as the webhook.

## Rollback

Restore the previous addon commit together with the database and filestore.
Do not uninstall the module to force an upgrade through — existing entries
must be preserved.

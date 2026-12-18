import logging

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PosRevolutPayout(models.Model):
    _name = "pos.revolut.payout"
    _description = "Revolut Payout"
    _order = "created_at desc, id desc"

    payout_id = fields.Char(string="Revolut Payout ID", required=True, index=True)
    payment_method_id = fields.Many2one(
        "pos.payment.method", required=True, ondelete="restrict", index=True
    )
    company_id = fields.Many2one(
        "res.company", required=True, ondelete="restrict", index=True
    )
    state = fields.Selection(
        selection=[
            ("processing", "Processing"),
            ("completed", "Completed"),
            ("failed", "Failed"),
        ],
        required=True,
        default="processing",
    )
    destination_type = fields.Selection(
        selection=[
            ("external_bank_account", "External Bank Account"),
            ("business_account", "Business Account"),
        ],
        required=True,
    )
    amount = fields.Monetary(
        string="Amount", currency_field="currency_id"
    )
    currency_id = fields.Many2one(
        "res.currency", required=True, ondelete="restrict"
    )
    amount_minor = fields.Integer(readonly=True)
    created_at = fields.Datetime(readonly=True)
    account_move_id = fields.Many2one(
        "account.move", readonly=True, ondelete="set null", copy=False
    )
    booked = fields.Boolean(default=False, readonly=True, copy=False)

    _sql_constraints = [
        ("unique_payout_id", "UNIQUE(payout_id)",
         "A Revolut payout can only be recorded once."),
    ]

    def _revolut_payout_require_booking_ready(self):
        self.ensure_one()
        method = self.payment_method_id
        if not method.revolut_clearing_account_id:
            raise UserError(_(
                "Configure a Revolut Clearing Account on the payment method %s "
                "before booking payouts.", method.display_name,
            ))
        if self.destination_type == "external_bank_account" and not method.revolut_payout_journal_id:
            raise UserError(_(
                "Configure a Revolut Payout Journal on the payment method %s "
                "before booking external payouts.", method.display_name,
            ))
        if self.destination_type == "business_account" and not method.revolut_clearing_account_id:
            raise UserError(_(
                "Configure a Revolut Clearing Account on the payment method %s "
                "before booking internal payouts.", method.display_name,
            ))
        return True

    def _revolut_payout_book(self):
        """Create the payout journal entry once. Returns the account.move."""
        self.ensure_one()
        if self.booked:
            return self.account_move_id
        if self.state != "completed":
            _logger.info(
                "Revolut payout %s in state %s is not booked",
                self.payout_id, self.state,
            )
            return self.env["account.move"]
        self._revolut_payout_require_booking_ready()
        method = self.payment_method_id
        clearing = method.revolut_clearing_account_id
        if self.destination_type == "external_bank_account":
            journal = method.revolut_payout_journal_id
            destination_account = journal.default_account_id
        else:
            journal = self.env["account.journal"].search([
                ("company_id", "=", self.company_id.id),
                ("type", "=", "general"),
            ], limit=1)
            destination_account = clearing
        if not destination_account:
            raise UserError(_(
                "No destination account available for Revolut payout %s.",
                self.payout_id,
            ))
        if not journal:
            raise UserError(_(
                "No journal available for Revolut payout %s.", self.payout_id,
            ))
        move = self.env["account.move"].create({
            "move_type": "entry",
            "journal_id": journal.id,
            "date": fields.Date.context_today(self),
            "ref": "Revolut payout %s" % self.payout_id,
            "line_ids": [
                (0, 0, {
                    "name": "Revolut payout %s" % self.payout_id,
                    "account_id": destination_account.id,
                    "debit": self.amount,
                    "credit": 0.0,
                }),
                (0, 0, {
                    "name": "Revolut payout %s clearing" % self.payout_id,
                    "account_id": clearing.id,
                    "debit": 0.0,
                    "credit": self.amount,
                }),
            ],
        })
        move.action_post()
        self.write({
            "account_move_id": move.id,
            "booked": True,
        })
        return move

    @api.model
    def _revolut_payout_from_api(self, payload, payment_method):
        """Upsert a payout from a Revolut API/webhook payload and book it."""
        payout_id = payload.get("id")
        if not payout_id:
            raise UserError(_("Revolut payout payload has no id."))
        state = payload.get("state") or "processing"
        destination_type = payload.get("destination_type")
        if destination_type not in ("external_bank_account", "business_account"):
            raise UserError(_(
                "Unknown Revolut payout destination type %s.", destination_type,
            ))
        currency = self.env["res.currency"].search([
            ("name", "=", (payload.get("currency") or "").upper()),
        ], limit=1)
        if not currency:
            raise UserError(_(
                "Revolut payout currency %s is not active.",
                payload.get("currency"),
            ))
        amount_minor = payload.get("amount")
        payout = self.sudo().search([("payout_id", "=", payout_id)], limit=1)
        values = {
            "payout_id": payout_id,
            "payment_method_id": payment_method.id,
            "company_id": payment_method.company_id.id,
            "state": state,
            "destination_type": destination_type,
            "currency_id": currency.id,
            "amount_minor": amount_minor if isinstance(amount_minor, int) else 0,
            "amount": (amount_minor or 0) / 100.0,
        }
        created_at = payload.get("created_at")
        if created_at:
            try:
                values["created_at"] = fields.Datetime.to_datetime(created_at)
            except (ValueError, TypeError):
                pass
        if payout:
            payout.write(values)
        else:
            payout = self.sudo().create(values)
        if payout.state == "completed" and not payout.booked:
            payout._revolut_payout_book()
        return payout

    @api.model
    def _revolut_payout_poll(self, payment_method, date_from=None, date_until=None):
        """Manual fallback: fetch payouts from Revolut and book missing ones.

        Uses the same dedup key (payout_id) as the webhook. Returns the list
        of payouts touched.
        """
        method = payment_method.sudo()
        credential = self.env["pos.revolut.merchant.credential"].sudo()._for_snapshot(
            method.company_id.id, method.revolut_environment,
            method.revolut_secret_reference,
        )
        secret = credential._resolve_secret()
        params = []
        if date_from:
            params.append(("from_created_date", fields.Datetime.to_datetime(date_from)
                           .strftime("%Y-%m-%dT%H:%M:%SZ")))
        if date_until:
            params.append(("to_created_date", fields.Datetime.to_datetime(date_until)
                           .strftime("%Y-%m-%dT%H:%M:%SZ")))
        hosts = {
            "sandbox": "https://sandbox-merchant.revolut.com",
            "production": "https://merchant.revolut.com",
        }
        url = hosts.get(method.revolut_environment, hosts["sandbox"]) + "/api/payouts"
        response = requests.get(
            url,
            params=params,
            headers={
                "Authorization": f"Bearer {secret}",
                "Revolut-Api-Version": "2026-08-17",
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        items = payload if isinstance(payload, list) else payload.get("payouts", [])
        touched = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            payout = self._revolut_payout_from_api(item, method)
            touched.append(payout)
        return touched

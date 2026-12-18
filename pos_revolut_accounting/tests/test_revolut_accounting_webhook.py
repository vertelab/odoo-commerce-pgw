import hashlib
import hmac
import json
import os
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon
from odoo.tests.common import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestRevolutAccountingWebhook(HttpCase):
    LOCATION_ID = "123e4567-e89b-12d3-a456-426614174000"
    TERMINAL_ID = "0e53f673-7705-473a-a263-89a3e7647c3d"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.fee_account = cls.env["account.account"].create({
            "name": "Revolut fee wh", "code": "991053",
            "account_type": "expense",
            "company_ids": [Command.set(cls.company.ids)],
        })
        cls.clearing_account = cls.env["account.account"].create({
            "name": "Revolut clearing wh", "code": "991055",
            "account_type": "asset_current", "reconcile": True,
            "company_ids": [Command.set(cls.company.ids)],
        })
        cls.journal = cls.env["account.journal"].search([
            ("company_id", "=", cls.company.id), ("type", "=", "bank"),
        ], limit=1)
        cls.method = cls.env["pos.payment.method"].create({
            "name": "Revolut webhook method",
            "payment_method_type": "terminal",
            "use_payment_terminal": "revolut",
            "revolut_environment": "sandbox",
            "revolut_location_id": cls.LOCATION_ID,
            "revolut_terminal_id": cls.TERMINAL_ID,
            "revolut_fulfilment_type": "eat_in",
            "revolut_secret_reference": "ODOO_REVOLUT_SECRET_WH_TEST",
            "revolut_fee_account_id": cls.fee_account.id,
            "revolut_clearing_account_id": cls.clearing_account.id,
            "revolut_payout_journal_id": cls.journal.id,
        })

    def _payload(self, **overrides):
        payload = {
            "id": str(uuid4()),
            "state": "completed",
            "destination_type": "external_bank_account",
            "amount": 984,
            "currency": self.company.currency_id.name,
            "created_at": "2026-12-17T10:00:00Z",
        }
        payload.update(overrides)
        return payload

    def _send(self, event, payout_payload, secret="test-secret", sign=True,
              timestamp="1700000000000"):
        body = json.dumps({"event": event, "data": {"payout": payout_payload}})
        headers = {"Content-Type": "application/json"}
        if sign:
            payload_to_sign = f"v1.{timestamp}.{body}".encode()
            sig = hmac.new(secret.encode(), payload_to_sign, hashlib.sha256).hexdigest()
            headers["Revolut-Signature"] = f"v1={sig}"
            headers["Revolut-Request-Timestamp"] = timestamp
        return self.url_open(
            "/pos_revolut_accounting/webhook", data=body, headers=headers
        )

    def test_completed_books_payout(self):
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "test-secret"}):
            response = self._send("PAYOUT_COMPLETED", payload)
        self.assertEqual(response.status_code, 200)
        payout = self.env["pos.revolut.payout"].search([
            ("payout_id", "=", payload["id"]),
        ], limit=1)
        self.assertTrue(payout)
        self.assertTrue(payout.booked)
        self.assertTrue(payout.account_move_id)

    def test_invalid_signature_rejected(self):
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "test-secret"}):
            response = self._send("PAYOUT_COMPLETED", payload, sign=False)
        self.assertEqual(response.status_code, 401)
        self.assertFalse(self.env["pos.revolut.payout"].search([
            ("payout_id", "=", payload["id"]),
        ]))

    def test_wrong_signature_rejected(self):
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "test-secret"}):
            response = self._send("PAYOUT_COMPLETED", payload, secret="wrong")
        self.assertEqual(response.status_code, 401)

    def test_idempotent(self):
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "test-secret"}):
            first = self._send("PAYOUT_COMPLETED", payload)
            second = self._send("PAYOUT_COMPLETED", payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        payouts = self.env["pos.revolut.payout"].search([
            ("payout_id", "=", payload["id"]),
        ])
        self.assertEqual(len(payouts), 1)
        moves = self.env["account.move"].search([("ref", "ilike", payload["id"])])
        self.assertEqual(len(moves), 1)

    # ---- Flag 3: per-webhook signing secret ----

    def test_per_webhook_secret_accepted(self):
        self.method.write({"revolut_webhook_signing_secret": "per-webhook-secret"})
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "global-secret"}):
            response = self._send("PAYOUT_COMPLETED", payload, secret="per-webhook-secret")
        self.assertEqual(response.status_code, 200)
        payout = self.env["pos.revolut.payout"].search([
            ("payout_id", "=", payload["id"]),
        ], limit=1)
        self.assertTrue(payout and payout.booked)

    def test_per_webhook_secret_rejects_global(self):
        self.method.write({"revolut_webhook_signing_secret": "per-webhook-secret"})
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "global-secret"}):
            response = self._send("PAYOUT_COMPLETED", payload, secret="global-secret")
        self.assertEqual(response.status_code, 401)
        self.assertFalse(self.env["pos.revolut.payout"].search([
            ("payout_id", "=", payload["id"]),
        ]))

    # ---- Flag 2: resolve payment method by currency ----

    def test_resolve_payment_method_by_currency(self):
        # A completed webhook for a payout in the company currency resolves
        # the single matching Revolut payment method and books the payout.
        payload = self._payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_WEBHOOK_SECRET": "test-secret"}):
            response = self._send("PAYOUT_COMPLETED", payload)
        self.assertEqual(response.status_code, 200)
        payout = self.env["pos.revolut.payout"].search([
            ("payout_id", "=", payload["id"]),
        ], limit=1)
        self.assertTrue(payout)
        self.assertEqual(payout.payment_method_id, self.method)
        self.assertTrue(payout.booked)

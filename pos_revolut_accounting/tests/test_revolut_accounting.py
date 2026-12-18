import os
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon
from odoo.exceptions import ValidationError
from odoo.tests.common import tagged


@tagged("post_install", "-at_install")
class TestRevolutAccounting(TestPointOfSaleCommon):
    LOCATION_ID = "123e4567-e89b-12d3-a456-426614174000"
    TERMINAL_ID = "0e53f673-7705-473a-a263-89a3e7647c3d"
    PAYMENT_ID = "2c2f3842-c34d-4cc3-a0fc-9ae40b04dfbf"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pos_config.sudo().write({"revolut_user_ids": [Command.link(cls.env.uid)]})
        cls.fee_account = cls.env["account.account"].create({
            "name": "Revolut fee", "code": "991043",
            "account_type": "expense",
            "company_ids": [Command.set(cls.company.ids)],
        })
        cls.fx_account = cls.env["account.account"].create({
            "name": "Revolut FX fee", "code": "991044",
            "account_type": "expense",
            "company_ids": [Command.set(cls.company.ids)],
        })
        cls.clearing_account = cls.env["account.account"].create({
            "name": "Revolut clearing", "code": "991045",
            "account_type": "asset_current", "reconcile": True,
            "company_ids": [Command.set(cls.company.ids)],
        })
        cls.outstanding = cls.env["account.account"].create({
            "name": "Revolut outstanding", "code": "991046",
            "account_type": "asset_current", "reconcile": True,
            "company_ids": [Command.set(cls.company.ids)],
        })
        cls.revolut_method = cls.bank_payment_method.copy({
            "name": "Revolut accounting test",
            "payment_method_type": "terminal",
            "use_payment_terminal": "revolut",
            "revolut_environment": "sandbox",
            "revolut_location_id": cls.LOCATION_ID,
            "revolut_terminal_id": cls.TERMINAL_ID,
            "revolut_fulfilment_type": "eat_in",
            "revolut_secret_reference": "ODOO_REVOLUT_SECRET_ACCOUNTING_TEST",
            "outstanding_account_id": cls.outstanding.id,
            "revolut_fee_account_id": cls.fee_account.id,
            "revolut_fx_fee_account_id": cls.fx_account.id,
            "revolut_clearing_account_id": cls.clearing_account.id,
        })
        cls.pos_config.write({
            "payment_method_ids": [Command.link(cls.revolut_method.id)],
            "auto_validate_terminal_payment": True,
        })
        cls.product = cls.env["product.product"].create({
            "name": "Revolut accounting product",
            "available_in_pos": True,
            "list_price": 12.34,
            "taxes_id": [Command.clear()],
        })

    def setUp(self):
        super().setUp()
        self.pos_config.open_ui()
        self.session = self.pos_config.current_session_id

    def _operation(self, fees=None, settled=None, state="verified"):
        return self.env["pos.revolut.payment.operation"].sudo().create({
            "payment_method_id": self.revolut_method.id,
            "company_id": self.company.id,
            "pos_config_id": self.pos_config.id,
            "pos_session_id": self.session.id,
            "order_uuid": str(uuid4()),
            "payment_line_uuid": str(uuid4()),
            "amount": 12.34,
            "amount_minor": 1234,
            "currency_id": self.session.currency_id.id,
            "currency_code": self.session.currency_id.name,
            "environment": "sandbox",
            "location_id": self.LOCATION_ID,
            "terminal_id": self.TERMINAL_ID,
            "fulfilment_type": "eat_in",
            "secret_reference": self.revolut_method.revolut_secret_reference,
            "state": state,
            "revolut_order_id": str(uuid4()),
            "revolut_payment_intent_id": str(uuid4()),
            "revolut_payment_id": str(uuid4()),
            "revolut_fees": fees or [],
            "revolut_settled_amount": settled or 0,
        })

    def _payment(self, operation):
        """Create the combined POS account.payment for the session."""
        return self.env["account.payment"].with_context(pos_payment=True).create({
            "amount": 12.34,
            "journal_id": self.revolut_method.journal_id.id,
            "force_outstanding_account_id": self.outstanding.id,
            "destination_account_id": self.company.account_default_pos_receivable_account_id.id,
            "pos_payment_method_id": self.revolut_method.id,
            "pos_session_id": self.session.id,
            "company_id": self.company.id,
            "payment_type": "inbound",
        })

    # 1.3
    def test_missing_accounts_raises(self):
        operation = self._operation(fees=[{"type": "acquiring", "amount": 250}])
        method = self.revolut_method.copy({
            "name": "Revolut no accounts",
            "revolut_environment": "sandbox",
            "revolut_location_id": self.LOCATION_ID,
            "revolut_terminal_id": self.TERMINAL_ID,
            "revolut_fulfilment_type": "eat_in",
            "revolut_secret_reference": "ODOO_REVOLUT_SECRET_ACCOUNTING_TEST2",
            "revolut_fee_account_id": False,
            "revolut_clearing_account_id": False,
        })
        with self.assertRaises(ValidationError):
            method._revolut_accounting_require_accounts()
        # the operation still exists untouched
        self.assertEqual(operation.revolut_accounting_state, "pending")

    # 2.1
    def test_fees_and_settled_captured_from_payment_evidence(self):
        operation = self._operation(state="pending")
        evidence = {
            "id": operation.revolut_payment_id,
            "order_id": operation.revolut_order_id,
            "amount": 1234,
            "currency": self.session.currency_id.name,
            "state": "completed",
            "fees": [{"type": "acquiring", "amount": 250, "currency": "SEK"}],
            "settled_amount": 984,
        }
        operation._apply_payment_observation("payment", evidence)
        self.assertEqual(operation.state, "verified")
        self.assertEqual(operation.revolut_fees,
                         [{"type": "acquiring", "amount": 250, "currency": "SEK"}])
        self.assertEqual(operation.revolut_settled_amount, 984)

    # 2.2
    def test_fee_line_booked_on_payment_move(self):
        operation = self._operation(
            fees=[{"type": "acquiring", "amount": 250, "currency": "SEK"}],
            settled=984,
        )
        payment = self._payment(operation)
        payment._generate_journal_entry()
        move = payment.move_id
        fee_lines = move.line_ids.filtered(
            lambda line: line.account_id == self.fee_account
        )
        clearing_lines = move.line_ids.filtered(
            lambda line: line.account_id == self.clearing_account
        )
        self.assertEqual(len(fee_lines), 1)
        self.assertAlmostEqual(fee_lines.debit, 2.50)
        self.assertEqual(len(clearing_lines), 1)
        self.assertAlmostEqual(clearing_lines.credit, 2.50)
        self.assertEqual(operation.revolut_accounting_state, "booked")
        self.assertEqual(operation.revolut_accounting_move_id, move)

    # 2.3
    def test_empty_fees_books_no_fee_line(self):
        operation = self._operation(fees=[], settled=1234)
        payment = self._payment(operation)
        payment._generate_journal_entry()
        move = payment.move_id
        self.assertFalse(move.line_ids.filtered(
            lambda line: line.account_id == self.fee_account
        ))
        self.assertEqual(operation.revolut_accounting_state, "skipped")

    # 2.4
    def test_fx_fee_uses_fx_account(self):
        operation = self._operation(
            fees=[{"type": "fx", "amount": 100, "currency": "SEK"}],
            settled=1134,
        )
        payment = self._payment(operation)
        payment._generate_journal_entry()
        move = payment.move_id
        fx_lines = move.line_ids.filtered(lambda line: line.account_id == self.fx_account)
        self.assertEqual(len(fx_lines), 1)
        self.assertAlmostEqual(fx_lines.debit, 1.00)
        self.assertFalse(move.line_ids.filtered(
            lambda line: line.account_id == self.fee_account
        ))

    # 2.5
    def test_fee_line_has_no_tax(self):
        operation = self._operation(
            fees=[{"type": "acquiring", "amount": 250, "currency": "SEK"}],
            settled=984,
        )
        payment = self._payment(operation)
        payment._generate_journal_entry()
        fee_line = payment.move_id.line_ids.filtered(
            lambda line: line.account_id == self.fee_account
        )
        self.assertFalse(fee_line.tax_ids)
        self.assertFalse(fee_line.tax_line_id)

    # ---- 3. Payout ----

    def _payout_payload(self, **overrides):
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

    def _payout_method(self, **overrides):
        values = {
            "name": "Revolut payout method",
            "revolut_environment": "sandbox",
            "revolut_location_id": self.LOCATION_ID,
            "revolut_terminal_id": self.TERMINAL_ID,
            "revolut_fulfilment_type": "eat_in",
            "revolut_secret_reference": "ODOO_REVOLUT_SECRET_ACCOUNTING_TEST",
            "revolut_fee_account_id": self.fee_account.id,
            "revolut_fx_fee_account_id": self.fx_account.id,
            "revolut_clearing_account_id": self.clearing_account.id,
            "revolut_payout_journal_id": self.revolut_method.journal_id.id,
        }
        values.update(overrides)
        return self.revolut_method.copy(values)

    # 3.1
    def test_payout_model_unique_payout_id(self):
        method = self._payout_method()
        payload = self._payout_payload()
        payout = self.env["pos.revolut.payout"]._revolut_payout_from_api(payload, method)
        self.assertEqual(payout.payout_id, payload["id"])
        self.assertTrue(payout.booked)
        with self.assertRaises(Exception):
            self.env["pos.revolut.payout"].sudo().create({
                "payout_id": payload["id"],
                "payment_method_id": method.id,
                "company_id": method.company_id.id,
                "state": "completed",
                "destination_type": "external_bank_account",
                "currency_id": self.company.currency_id.id,
                "amount": 1.0,
            })

    # 3.2 external
    def test_external_payout_books_bank_journal(self):
        method = self._payout_method()
        bank_journal = self.revolut_method.journal_id
        payout = self.env["pos.revolut.payout"]._revolut_payout_from_api(
            self._payout_payload(), method,
        )
        move = payout.account_move_id
        self.assertTrue(move)
        self.assertEqual(move.journal_id, bank_journal)
        bank_line = move.line_ids.filtered(
            lambda line: line.account_id == bank_journal.default_account_id
        )
        clearing_line = move.line_ids.filtered(
            lambda line: line.account_id == self.clearing_account
        )
        self.assertAlmostEqual(bank_line.debit, 9.84)
        self.assertAlmostEqual(clearing_line.credit, 9.84)

    # 3.2 internal
    def test_internal_payout_books_clearing(self):
        method = self._payout_method()
        payout = self.env["pos.revolut.payout"]._revolut_payout_from_api(
            self._payout_payload(destination_type="business_account"), method,
        )
        move = payout.account_move_id
        self.assertTrue(move)
        clearing_lines = move.line_ids.filtered(
            lambda line: line.account_id == self.clearing_account
        )
        self.assertEqual(len(clearing_lines), 2)
        self.assertAlmostEqual(sum(clearing_lines.mapped("debit")), 9.84)
        self.assertAlmostEqual(sum(clearing_lines.mapped("credit")), 9.84)

    # 3.3
    def test_failed_payout_books_nothing(self):
        method = self._payout_method()
        payout = self.env["pos.revolut.payout"]._revolut_payout_from_api(
            self._payout_payload(state="failed"), method,
        )
        self.assertFalse(payout.booked)
        self.assertFalse(payout.account_move_id)
        self.assertFalse(self.env["account.move"].search([
            ("ref", "ilike", payout.payout_id),
        ]))

    # 3.4
    def test_payout_dedup_same_payout_id(self):
        method = self._payout_method()
        payload = self._payout_payload()
        first = self.env["pos.revolut.payout"]._revolut_payout_from_api(payload, method)
        second = self.env["pos.revolut.payout"]._revolut_payout_from_api(payload, method)
        self.assertEqual(first, second)
        moves = self.env["account.move"].search([
            ("ref", "ilike", payload["id"]),
        ])
        self.assertEqual(len(moves), 1)

    # ---- 5. Poll ----

    def _poll_payload(self, **overrides):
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

    # 5.1
    def test_poll_books_missing_payout(self):
        method = self._payout_method()
        payload = self._poll_payload()
        with patch.dict(os.environ, {"ODOO_REVOLUT_SECRET_ACCOUNTING_TEST": "test-key"}), patch(
            "odoo.addons.pos_revolut_accounting.models.revolut_payout.requests.get"
        ) as get_mock:
            get_mock.return_value.json.return_value = [payload]
            get_mock.return_value.raise_for_status.return_value = None
            touched = self.env["pos.revolut.payout"]._revolut_payout_poll(method)
        self.assertEqual(len(touched), 1)
        payout = touched[0]
        self.assertEqual(payout.payout_id, payload["id"])
        self.assertTrue(payout.booked)

    # 5.2
    def test_poll_after_webhook_no_double_booking(self):
        method = self._payout_method()
        payload = self._poll_payload()
        self.env["pos.revolut.payout"]._revolut_payout_from_api(payload, method)
        with patch.dict(os.environ, {"ODOO_REVOLUT_SECRET_ACCOUNTING_TEST": "test-key"}), patch(
            "odoo.addons.pos_revolut_accounting.models.revolut_payout.requests.get"
        ) as get_mock:
            get_mock.return_value.json.return_value = [payload]
            get_mock.return_value.raise_for_status.return_value = None
            touched = self.env["pos.revolut.payout"]._revolut_payout_poll(method)
        self.assertEqual(len(touched), 1)
        moves = self.env["account.move"].search([("ref", "ilike", payload["id"])])
        self.assertEqual(len(moves), 1)

    # ---- Flag 1: multiple verified operations in one session ----

    def test_two_operations_in_session_both_booked(self):
        first = self._operation(
            fees=[{"type": "acquiring", "amount": 250, "currency": "SEK"}],
            settled=984,
        )
        second = self._operation(
            fees=[{"type": "acquiring", "amount": 100, "currency": "SEK"}],
            settled=1134,
        )
        payment = self._payment(first)
        payment._generate_journal_entry()
        move = payment.move_id
        fee_lines = move.line_ids.filtered(
            lambda line: line.account_id == self.fee_account
        )
        self.assertEqual(len(fee_lines), 2)
        self.assertAlmostEqual(sum(fee_lines.mapped("debit")), 3.50)
        self.assertEqual(first.revolut_accounting_state, "booked")
        self.assertEqual(second.revolut_accounting_state, "booked")

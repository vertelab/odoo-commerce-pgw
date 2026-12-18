import logging

from odoo import Command, models

_logger = logging.getLogger(__name__)


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def _revolut_accounting_operation(self):
        """Return the verified Revolut payment operation for this payment.

        The POS session payment is a combined account.payment for the whole
        session and payment method. The fee lines are attached only when the
        session contains exactly one verified Revolut operation for this
        method; otherwise the fee is booked on the operation's own payment.
        """
        self.ensure_one()
        method = self.pos_payment_method_id
        if not method or method.use_payment_terminal != "revolut" or not self.pos_session_id:
            return self.env["pos.revolut.payment.operation"].browse()
        operations = self.env["pos.revolut.payment.operation"].sudo().search([
            ("payment_method_id", "=", method.id),
            ("pos_session_id", "=", self.pos_session_id.id),
            ("state", "=", "verified"),
            ("revolut_accounting_state", "=", "pending"),
        ])
        if len(operations) != 1:
            return self.env["pos.revolut.payment.operation"].browse()
        return operations

    def _revolut_fee_lines(self):
        """Return the fee/clearing move line commands for this payment."""
        self.ensure_one()
        operation = self._revolut_accounting_operation()
        if not operation or operation.revolut_accounting_state == "booked":
            return []
        fees = operation.revolut_fees or []
        if not fees:
            operation.write({
                "revolut_accounting_state": "skipped",
                "revolut_accounting_error": False,
            })
            _logger.info(
                "Revolut operation %s has no fees; no fee line booked", operation.id
            )
            return []
        method = self.pos_payment_method_id
        try:
            method._revolut_accounting_require_accounts()
        except Exception as error:  # ValidationError
            operation.write({
                "revolut_accounting_state": "error",
                "revolut_accounting_error": str(error),
            })
            raise
        clearing = method.revolut_clearing_account_id
        lines = []
        for fee in fees:
            if not isinstance(fee, dict):
                continue
            amount = fee.get("amount")
            if not isinstance(amount, int) or amount <= 0:
                continue
            fee_type = fee.get("type")
            if fee_type == "fx" and method.revolut_fx_fee_account_id:
                account = method.revolut_fx_fee_account_id
            else:
                account = method.revolut_fee_account_id
            amount_currency = amount / 100.0
            lines.append(Command.create({
                "name": "Revolut fee (%s)" % (fee_type or "fee"),
                "account_id": account.id,
                "debit": amount_currency,
                "credit": 0.0,
                "tax_ids": [Command.clear()],
            }))
            lines.append(Command.create({
                "name": "Revolut fee clearing (%s)" % (fee_type or "fee"),
                "account_id": clearing.id,
                "debit": 0.0,
                "credit": amount_currency,
                "tax_ids": [Command.clear()],
            }))
        return lines

    def _generate_move_vals(self, write_off_line_vals=None, force_balance=None, line_ids=None):
        res = super()._generate_move_vals(
            write_off_line_vals=write_off_line_vals,
            force_balance=force_balance,
            line_ids=line_ids,
        )
        fee_lines = self._revolut_fee_lines()
        if fee_lines:
            res["line_ids"] = list(res.get("line_ids") or []) + fee_lines
        return res

    def _generate_journal_entry(self, write_off_line_vals=None, force_balance=None, line_ids=None):
        result = super()._generate_journal_entry(
            write_off_line_vals=write_off_line_vals,
            force_balance=force_balance,
            line_ids=line_ids,
        )
        for payment in self:
            operation = payment._revolut_accounting_operation()
            if (operation and operation.revolut_accounting_state == "pending"
                    and payment.move_id):
                operation.write({
                    "revolut_accounting_state": "booked",
                    "revolut_accounting_move_id": payment.move_id.id,
                })
        return result

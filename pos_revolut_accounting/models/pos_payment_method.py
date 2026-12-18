from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    revolut_fee_account_id = fields.Many2one(
        "account.account",
        string="Revolut Fee Account",
        copy=False,
        groups="point_of_sale.group_pos_manager",
        help="Expense account for the Revolut acquiring fee (e.g. BAS 6570 or 6040). "
             "The fee is a VAT-free cost.",
    )
    revolut_fx_fee_account_id = fields.Many2one(
        "account.account",
        string="Revolut FX Fee Account",
        copy=False,
        groups="point_of_sale.group_pos_manager",
        help="Optional separate expense account for Revolut FX fees. "
             "When empty, the Revolut Fee Account is used.",
    )
    revolut_clearing_account_id = fields.Many2one(
        "account.account",
        string="Revolut Clearing Account",
        copy=False,
        groups="point_of_sale.group_pos_manager",
        help="Clearing account for Revolut settlements (e.g. BAS 1686). "
             "Fees are credited here and payouts are debited here.",
    )
    revolut_payout_journal_id = fields.Many2one(
        "account.journal",
        string="Revolut Payout Journal",
        domain=[("type", "=", "bank")],
        copy=False,
        groups="point_of_sale.group_pos_manager",
        help="Bank journal debited when Revolut pays out to an external bank account.",
    )
    revolut_webhook_signing_secret = fields.Char(
        string="Revolut Webhook Signing Secret",
        copy=False,
        groups="base.group_system",
        help="Per-webhook signing secret from Revolut Merchant API "
             "(GET /api/webhooks/{id} -> signing_secret). Used to verify the "
             "Revolut-Signature header for payouts on this payment method. "
             "When empty, the global ODOO_REVOLUT_WEBHOOK_SECRET / odoo.conf "
             "revolut_webhook_secret is used.",
    )

    @api.constrains("revolut_fee_account_id", "revolut_fx_fee_account_id",
                    "revolut_clearing_account_id", "company_id")
    def _check_revolut_accounting_accounts(self):
        for method in self:
            for field_name in ("revolut_fee_account_id", "revolut_fx_fee_account_id",
                               "revolut_clearing_account_id"):
                account = method[field_name]
                if not account:
                    continue
                if method.company_id and method.company_id not in account.company_ids:
                    raise ValidationError(_(
                        "The Revolut accounting account %(account)s must belong to "
                        "the payment method's company %(company)s.",
                        account=account.display_name,
                        company=method.company_id.display_name,
                    ))

    def _revolut_accounting_require_accounts(self):
        """Raise a clear error when the fee booking cannot choose an account."""
        self.ensure_one()
        if not self.revolut_fee_account_id:
            raise ValidationError(_(
                "Configure a Revolut Fee Account on the payment method %s before "
                "booking Revolut fees.", self.display_name,
            ))
        if not self.revolut_clearing_account_id:
            raise ValidationError(_(
                "Configure a Revolut Clearing Account on the payment method %s before "
                "booking Revolut fees.", self.display_name,
            ))
        return True

import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)


class PosRevolutPaymentOperation(models.Model):
    _inherit = "pos.revolut.payment.operation"

    revolut_fees = fields.Json(readonly=True, copy=False)
    revolut_settled_amount = fields.Integer(readonly=True, copy=False)
    revolut_accounting_state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("booked", "Booked"),
            ("skipped", "Skipped"),
            ("error", "Error"),
        ],
        default="pending",
        readonly=True,
        copy=False,
    )
    revolut_accounting_move_id = fields.Many2one(
        "account.move", readonly=True, ondelete="set null", copy=False
    )
    revolut_accounting_error = fields.Char(readonly=True, copy=False)

    def _apply_payment_observation(self, kind, evidence=None):
        """Capture Revolut fee data when the payment becomes verified."""
        result = super()._apply_payment_observation(kind, evidence)
        if (kind == "payment" and isinstance(evidence, dict)
                and evidence.get("state") in ("captured", "completed")):
            fees = evidence.get("fees") or []
            settled = evidence.get("settled_amount")
            self.sudo().write({
                "revolut_fees": fees if isinstance(fees, list) else [],
                "revolut_settled_amount": settled if isinstance(settled, int) else 0,
            })
        return result

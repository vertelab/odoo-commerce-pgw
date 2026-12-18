from odoo import fields, models


class RevolutPayoutPoll(models.TransientModel):
    _name = "pos.revolut.payout.poll"
    _description = "Poll Revolut Payouts"

    payment_method_id = fields.Many2one(
        "pos.payment.method",
        required=True,
        domain=[("use_payment_terminal", "=", "revolut")],
    )
    date_from = fields.Datetime(string="From")
    date_until = fields.Datetime(string="Until")

    def action_poll(self):
        self.ensure_one()
        payouts = self.env["pos.revolut.payout"].sudo()._revolut_payout_poll(
            self.payment_method_id, self.date_from, self.date_until,
        )
        return {
            "type": "ir.actions.act_window",
            "name": "Revolut Payouts",
            "res_model": "pos.revolut.payout",
            "view_mode": "list,form",
            "domain": [("id", "in", [p.id for p in payouts])],
        }

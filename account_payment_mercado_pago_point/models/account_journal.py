from odoo import fields, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    mp_point_terminal_ids = fields.One2many("mercado_pago.point.terminal", "journal_id", string="Point terminals")

    def _mp_point_default_terminal(self, payment_method_code, current):
        """Terminal to propose on a payment or wizard: keep the current one if it still fits."""
        if payment_method_code != "mp_point" or not self:
            return self.env["mercado_pago.point.terminal"]
        terminals = self._mp_point_user_terminals()
        return current if current in terminals else terminals[:1]

    def _mp_point_user_terminals(self):
        # Explicit filter: stored computes run as superuser, so record rules do not apply here.
        user = self.env.user
        return self.mp_point_terminal_ids.filtered(lambda t: not t.user_ids or user in t.user_ids)

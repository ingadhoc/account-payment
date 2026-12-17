from odoo import Command, models


class AccountMove(models.Model):
    _inherit = "account.move"

    def button_cancel(self):
        # This module allows paying draft entries: core only unreconciles posted ones on cancel
        draft_moves = self.filtered(lambda move: move.state == "draft")
        draft_moves.line_ids.remove_move_reconcile()
        draft_moves.matched_payment_ids = [Command.clear()]
        return super().button_cancel()

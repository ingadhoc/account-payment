from odoo import models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _get_check_transfer_account(self):
        """Transfer account of the company, or of its closest parent that has one, as internal transfers do."""
        self.ensure_one()
        # sudo: the parent companies may not be among the active ones
        return self.sudo().parent_ids[::-1].filtered("transfer_account_id")[:1].transfer_account_id

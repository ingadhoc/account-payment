##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import models


class L10nLatamCheck(models.Model):
    _inherit = "l10n_latam.check"

    def action_check_return(self):
        """The return is for the amount of the checks, not for the open debt of the customer (task 80427)."""
        action = super().action_check_return()
        action["context"]["default_skip_to_pay_autofill"] = True
        return action

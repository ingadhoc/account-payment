##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################

from odoo import api, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def _bundle_financing_surcharge(self):
        """Surcharge of the bundle lines, signed as payment_total_signed signs their totals."""
        self.ensure_one()
        return sum(
            -link.financing_surcharge if link.payment_type != self.payment_type else link.financing_surcharge
            for link in self.link_payment_ids
        )

    @api.depends("link_payment_ids.financing_surcharge", "main_payment_id.link_payment_ids.financing_surcharge")
    def _compute_payment_difference(self):
        super()._compute_payment_difference()
        for rec in self:
            bundle = rec.main_payment_id or rec
            if not bundle.is_main_payment:
                continue
            # The surcharge is invoiced on posting, so it is not paying the debt that is selected
            # now: the bundle subtracted it with the line total and here it goes back.
            rec.payment_difference += bundle._bundle_financing_surcharge()

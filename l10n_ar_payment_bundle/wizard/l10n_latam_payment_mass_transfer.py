from odoo import models


class L10nLatamPaymentMassTransfer(models.TransientModel):
    _inherit = "l10n_latam.payment.mass.transfer"

    def _compute_to_journal_domain(self):
        """EXTENDS l10n_latam_check_ux: leave out the inbound and outbound bundle journals."""
        super()._compute_to_journal_domain()
        for rec in self:
            rec.to_journal_domain = [
                *rec.to_journal_domain,
                # by payment method: the root company's bundle journals are also reachable from its branches
                ("inbound_payment_method_line_ids", "not any", [("payment_method_id.code", "=", "payment_bundle")]),
                ("outbound_payment_method_line_ids", "not any", [("payment_method_id.code", "=", "payment_bundle")]),
            ]

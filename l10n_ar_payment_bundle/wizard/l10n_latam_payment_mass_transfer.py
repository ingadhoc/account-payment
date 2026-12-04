from odoo import api, fields, models


class L10nLatamPaymentMassTransfer(models.TransientModel):
    _inherit = "l10n_latam.payment.mass.transfer"

    to_journal_domain = fields.Json(
        compute="_compute_to_journal_domain",
        readonly=True,
    )

    to_journal_id = fields.Many2one(
        domain="to_journal_domain",
    )

    @api.depends("from_journal_id", "from_journal_currency_id")
    def _compute_to_journal_domain(self):
        """Native destination domain excluding the inbound and outbound bundle journals.

        The currency is compared as the journal's or, when it has none, its company's: a journal without
        currency and one with the company currency set are the same currency.
        """
        for rec in self:
            currency = rec.from_journal_currency_id or rec.from_journal_id.company_id.currency_id
            rec.to_journal_domain = [
                ("type", "in", ("bank", "cash")),
                ("id", "!=", rec.from_journal_id.id),
                "|",
                ("currency_id", "=", currency.id),
                "&",
                ("currency_id", "=", False),
                ("company_id.currency_id", "=", currency.id),
                # by payment method: the root company's bundle journals are also reachable from its branches
                ("inbound_payment_method_line_ids", "not any", [("payment_method_id.code", "=", "payment_bundle")]),
                ("outbound_payment_method_line_ids", "not any", [("payment_method_id.code", "=", "payment_bundle")]),
            ]

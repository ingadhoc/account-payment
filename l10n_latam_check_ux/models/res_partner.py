from datetime import timedelta

from odoo import fields, models

ADD_CHECK_CREDIT_PARAM = "l10n_latam_check_ux.add_check_credit"
ADD_ENDORSED_CHECK_CREDIT_PARAM = "l10n_latam_check_ux.add_endorsed_check_credit"
# legal term to present a check for collection, counted from its payment date
ENDORSED_CHECK_GRACE_DAYS = 30


class ResPartner(models.Model):
    _inherit = "res.partner"

    l10n_latam_check_credit_exempt = fields.Boolean(
        string="Exclude Third Party Checks from Credit",
        help="The third party checks of this contact are not added to its credit taken, "
        "even when the global setting to include them is on.",
    )

    def _get_on_hand_checks_credit(self, company):
        """Amount of the third party checks on hand, in the currency of ``company``.

        The customer handed them over, so its debt is settled in the books (``credit``), but the
        money is not in the bank until the check is deposited, whether it is due or not. The credit limit warning adds them up
        on top of the accounting debt, the same way it adds the orders to invoice.

        ``credit`` is left untouched on purpose: it must match the partner ledger.

        With the endorsed setting on, the checks handed over to a vendor keep adding up until
        ``ENDORSED_CHECK_GRACE_DAYS`` days after their payment date.

        Checks of every company of the hierarchy (branches) are taken, the same way the standard
        ``credit`` adds up the journal items. Returns 0 when the global setting is off
        or the commercial partner is flagged as exempt.
        """
        self.ensure_one()
        if not self.env["ir.config_parameter"].sudo().get_param(ADD_CHECK_CREDIT_PARAM):
            return 0.0
        if self.commercial_partner_id.l10n_latam_check_credit_exempt:
            return 0.0
        today = fields.Date.context_today(self)
        base_domain = [
            ("payment_id.partner_id.commercial_partner_id", "=", self.commercial_partner_id.id),
            ("company_id", "child_of", company.root_id.id),
        ]
        groups = (
            self.env["l10n_latam.check"]
            .sudo()
            ._read_group(
                base_domain
                + [
                    # on hand: the check sits in a third party checks journal. Deposited, endorsed or
                    # rejected checks (returned to the customer, who owes them again) leave it.
                    (
                        "current_journal_id.inbound_payment_method_line_ids.payment_method_id.code",
                        "=",
                        "in_third_party_checks",
                    ),
                ],
                groupby=["payment_id"],
                aggregates=["amount:sum"],
            )
        )
        # checks can be in another currency (e.g. USD checks): convert them as the orders to invoice
        total = sum(
            payment.currency_id._convert(amount, company.currency_id, company, today) for payment, amount in groups
        )
        if self.env["ir.config_parameter"].sudo().get_param(ADD_ENDORSED_CHECK_CREDIT_PARAM):
            for check in self._get_endorsed_checks(base_domain, today):
                total += check.payment_id.currency_id._convert(check.amount, company.currency_id, company, today)
        return total

    def _get_endorsed_checks(self, base_domain, today):
        """Checks handed over to a vendor that are still within the term to be presented for collection."""
        # An endorsed check has no current journal (its last operation is outbound), and so does a check
        # returned to the customer: the last operation tells them apart.
        candidates = (
            self.env["l10n_latam.check"]
            .sudo()
            .search(
                base_domain
                + [
                    ("current_journal_id", "=", False),
                    ("payment_id.state", "not in", ("draft", "canceled")),
                    ("payment_date", ">=", today - timedelta(days=ENDORSED_CHECK_GRACE_DAYS)),
                ]
            )
        )

        def is_endorsed(check):
            last_operation = check._get_last_operation()
            return (
                last_operation.payment_type == "outbound"
                and last_operation.partner_type == "supplier"
                and last_operation.payment_method_code == "out_third_party_checks"
            )

        return candidates.filtered(is_endorsed)

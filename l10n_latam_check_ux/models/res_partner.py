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
        if not self.env["ir.config_parameter"].sudo().get_bool(ADD_CHECK_CREDIT_PARAM):
            return 0.0
        if self.commercial_partner_id.l10n_latam_check_credit_exempt:
            return 0.0
        today = fields.Date.context_today(self)
        # on hand: the check is in portfolio. Deposited, endorsed, returned checks and the ones in a rejected
        # checks journal (even with the third party checks method) are left out.
        state_domain = [("check_state", "=", "on_hand")]
        if self.env["ir.config_parameter"].sudo().get_bool(ADD_ENDORSED_CHECK_CREDIT_PARAM):
            state_domain = [
                "|",
                ("check_state", "=", "on_hand"),
                "&",
                ("check_state", "=", "endorsed"),
                ("payment_date", ">=", today - timedelta(days=ENDORSED_CHECK_GRACE_DAYS)),
            ]
        groups = (
            self.env["l10n_latam.check"]
            .sudo()
            ._read_group(
                [
                    ("payment_id.partner_id.commercial_partner_id", "=", self.commercial_partner_id.id),
                    ("company_id", "child_of", company.root_id.id),
                ]
                + state_domain,
                groupby=["payment_id"],
                aggregates=["amount:sum"],
            )
        )
        # checks can be in another currency (e.g. USD checks): convert them as the orders to invoice
        return sum(
            payment.currency_id._convert(amount, company.currency_id, company, today) for payment, amount in groups
        )

##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import _, api, fields, models


class AccountCheckReturnWizard(models.TransientModel):
    """Return rejected checks to the customer, with the same choice of where the debt stays as when rejecting."""

    _name = "account.check.return.wizard"
    _inherit = "l10n_latam.check.return.mixin"
    _description = "Return Third Party Checks to the Customer Wizard"

    case_description = fields.Char(
        compute="_compute_case_description",
        string="Action Summary",
    )

    @api.depends("return_debt")
    def _compute_case_description(self):
        for rec in self:
            checks = rec._get_checks()
            if not checks:
                rec.case_description = False
                continue
            parts = [_("%d rejected check(s): customer debit will be created.") % len(checks)]
            if rec.return_debt == "invoice":
                parts.append(_("The invoices the checks had paid are open again, instead of the customer debit."))
            rec.case_description = "  ".join(parts)

    def action_confirm(self):
        checks = self._get_checks()
        checks._check_action_allowed("return")
        # one return per check, as when rejecting: the returns of checks of different receipts can reopen their invoices
        for check in checks:
            self._create_customer_return_payment(
                check, check.current_journal_id, _("Check return - customer debit: %s") % check.name
            ).action_post()
        return self._open_check_operations(checks)

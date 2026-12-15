##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class L10nLatamCheckReturnMixin(models.AbstractModel):
    """What the wizards that return third party checks to the customer share: the date, where the customer debt
    stays, its preview and the return receipt."""

    _name = "l10n_latam.check.return.mixin"
    _description = "Return Third Party Checks to the Customer"

    date = fields.Date(
        default=fields.Date.context_today,
        required=True,
    )
    return_debt = fields.Selection(
        selection=lambda self: self.env["account.payment"]._fields["l10n_latam_check_return_debt"].selection,
        string="Customer Debt",
        default="return_receipt",
        help="Where the customer owes the returned checks again. In the Return Receipt: the return stays open as the "
        "debt. Reopen the Invoices: the invoices the checks had paid are open again, starting from the one with the "
        "latest due date.",
    )
    return_debt_preview = fields.Html(
        string="Invoices After the Return",
        compute="_compute_return_debt_preview",
        help="How the invoices the checks had paid stay once they are returned to the customer.",
    )

    def _returns_to_customer(self):
        return True

    @api.depends("return_debt", "date")
    def _compute_return_debt_preview(self):
        for rec in self:
            checks = rec._get_checks()
            if not rec._returns_to_customer() or rec.return_debt != "invoice" or not checks:
                rec.return_debt_preview = False
                continue
            # each check is returned on its own, but the returns of the checks of one receipt add up
            rec.return_debt_preview = self.env["account.payment"]._l10n_latam_check_reopen_preview(
                {
                    receipt: receipt_checks._l10n_latam_check_company_amount(rec.date)
                    for receipt, receipt_checks in checks.grouped("payment_id").items()
                }
            )

    def _get_checks(self):
        return self.env["l10n_latam.check"].browse(self.env.context.get("active_ids", []))

    def _check_payment_vals(self):
        """Extra vals common to the payments created to register the check movement.

        account_payment_pro (an optional dependency, not in this module's manifest) auto-fills
        to_pay_move_line_ids on new payments with the partner's open debt. These payments only
        register the check movement and must not reconcile existing debt, so we opt out via
        skip_to_pay_autofill. The field only exists when account_payment_pro is installed.
        """
        if "skip_to_pay_autofill" in self.env["account.payment"]._fields:
            return {"skip_to_pay_autofill": True}
        return {}

    @api.model
    def _get_return_method_line(self, journal):
        lines = journal._get_available_payment_method_lines("outbound")
        method_line = (
            lines.filtered(lambda x: x.code == "return_third_party_checks")[:1]
            or lines.filtered(lambda x: x.code == "out_third_party_checks")[:1]
        )
        if not method_line:
            raise UserError(
                _(
                    "The journal '%s' needs an outbound payment method of type 'Return Third Party Check' "
                    "or 'Third Party Check (out)' to return the rejected check to the customer and generate the debt."
                )
                % journal.display_name
            )
        return method_line

    def _create_customer_return_payment(self, check, journal, memo):
        """Outbound payment from ``journal`` returning the check to the customer that gave it (generates AR debt)."""
        return self.env["account.payment"].create(
            {
                "date": self.date,
                "amount": check.amount,
                "currency_id": check.currency_id.id,
                "partner_id": check.payment_id.partner_id.id,
                "payment_type": "outbound",
                "partner_type": "customer",
                "journal_id": journal.id,
                "company_id": check.company_id.id,
                "payment_method_line_id": self._get_return_method_line(journal).id,
                "memo": memo,
                "l10n_latam_move_check_ids": [Command.link(check.id)],
                "l10n_latam_check_return_debt": self.return_debt,
                **self._check_payment_vals(),
            }
        )

    def _open_check_operations(self, checks):
        """Open the operations of the checks."""
        operations = (checks.operation_ids | checks.payment_id).filtered(lambda x: x.state not in ("draft", "canceled"))
        return {
            "name": _("Check Operations"),
            "type": "ir.actions.act_window",
            "res_model": "account.payment",
            "views": [
                (self.env.ref("l10n_latam_check.view_account_third_party_check_operations_tree").id, "list"),
                (False, "form"),
            ],
            "context": {"create": False},
            "domain": [("id", "in", operations.ids)],
        }

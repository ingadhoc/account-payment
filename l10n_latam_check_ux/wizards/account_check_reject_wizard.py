##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from datetime import timedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class AccountCheckRejectWizard(models.TransientModel):
    _name = "account.check.reject.wizard"
    _description = "Reject Third Party Check Wizard"

    date = fields.Date(
        default=fields.Date.context_today,
        required=True,
    )
    company_id = fields.Many2one(
        "res.company",
        compute="_compute_company_id",
        help="Company of the checks being rejected. The rejection is always processed within it.",
    )
    rejected_journal_id = fields.Many2one(
        "account.journal",
        string="Rejected Checks Journal",
        required=True,
        domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]",
        help="Journal used for rejected third-party checks (e.g. 'Cheques de Terceros Rechazados').",
    )
    return_to_customer = fields.Boolean(
        string="Return to Customer Now",
        default=True,
        help="Return the checks to the customer that gave them, with a debit for their amount. Unchecked, the checks "
        "stay in the rejected checks journal, to return them later with the Return to Customer action.",
    )
    return_debt = fields.Selection(
        selection=lambda self: self.env["account.payment"]._fields["l10n_latam_check_return_debt"].selection,
        string="Customer Debt",
        default="return_receipt",
        help="Where the customer owes the returned checks again. In the Return Receipt: the return stays open as the "
        "debt. Reopen the Invoices: the invoices the checks had paid are open again, starting from the one with the "
        "latest due date.",
    )
    case_description = fields.Char(
        compute="_compute_case_description",
        string="Action Summary",
    )
    return_debt_preview = fields.Html(
        string="Invoices After the Return",
        compute="_compute_return_debt_preview",
        help="How the invoices the checks had paid stay once they are returned to the customer.",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        checks = self.env["l10n_latam.check"].browse(self.env.context.get("active_ids", []))
        for check in checks:
            if not check.can_reject:
                raise UserError(
                    _("Check '%s' cannot be rejected. Only third-party checks in valid states can be rejected.")
                    % check.name
                )
        if "rejected_journal_id" in fields_list and not res.get("rejected_journal_id"):
            res["rejected_journal_id"] = (
                self.env["account.journal"]
                .search(
                    [("l10n_latam_rejected_checks", "=", True), ("company_id", "in", checks.company_id.ids)],
                    limit=1,
                )
                .id
            )
        return res

    @api.depends_context("active_ids")
    def _compute_company_id(self):
        for rec in self:
            rec.company_id = rec._get_checks().company_id[:1]

    @api.depends("rejected_journal_id", "return_to_customer", "return_debt")
    def _compute_case_description(self):
        for rec in self:
            checks = rec._get_checks()
            if not checks:
                rec.case_description = False
                continue
            on_hand = checks.filtered(lambda c: rec._get_case_type(c) == "on_hand")
            endorsed = checks.filtered(lambda c: rec._get_case_type(c) == "endorsed")
            deposited = checks.filtered(lambda c: rec._get_case_type(c) == "deposited")
            parts = []
            if rec.return_to_customer:
                if on_hand:
                    parts.append(
                        _(
                            "%d check(s) in portfolio: transfer to the rejected checks journal + customer debit will be "
                            "created."
                        )
                        % len(on_hand)
                    )
                if endorsed:
                    parts.append(
                        _("%d endorsed check(s): supplier receipt + customer debit will be created.") % len(endorsed)
                    )
                if deposited:
                    parts.append(
                        _("%d deposited check(s): bank outgoing transfer + customer debit will be created.")
                        % len(deposited)
                    )
                if rec.return_debt == "invoice":
                    parts.append(_("The invoices the checks had paid are open again, instead of the customer debit."))
            else:
                if on_hand:
                    parts.append(
                        _("%d check(s) in portfolio: transfer to the rejected checks journal will be created.")
                        % len(on_hand)
                    )
                if endorsed:
                    parts.append(_("%d endorsed check(s): supplier receipt will be created.") % len(endorsed))
                if deposited:
                    parts.append(_("%d deposited check(s): bank outgoing transfer will be created.") % len(deposited))
                parts.append(_("The checks stay in the rejected checks journal, to return them to the customer later."))
            rec.case_description = "  ".join(parts) if parts else False

    @api.depends("return_to_customer", "return_debt", "date")
    def _compute_return_debt_preview(self):
        for rec in self:
            checks = rec._get_checks()
            if not rec.return_to_customer or rec.return_debt != "invoice" or not checks:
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

    def _get_case_type(self, check):
        """Return 'on_hand' if the check is still in portfolio, 'endorsed' if it was given to a supplier,
        'deposited' if it is in a bank journal."""
        # in portfolio goes first: a check transferred to another portfolio journal is not in its original journal
        if check.check_state == "on_hand":
            return "on_hand"
        if check.current_journal_id and check.current_journal_id != check.original_journal_id:
            return "deposited"
        return "endorsed"

    def action_confirm(self):
        checks = self._get_checks()
        if not checks:
            raise UserError(_("No checks selected."))

        # The rejection must stay within the company that holds the check: creating the
        # payments in another company of the branch tree silently moves the check there
        # (company_id is computed from its last operation) and books the customer debt in
        # the wrong company. check_company does not catch it because Odoo accepts records
        # of a parent company on a branch.
        companies = checks.company_id
        if len(companies) > 1:
            raise UserError(_("All selected checks must belong to the same company."))
        if self.rejected_journal_id.company_id != companies:
            raise UserError(
                _("The journal '%(journal)s' belongs to '%(journal_company)s' but the check belongs to '%(company)s'.")
                % {
                    "journal": self.rejected_journal_id.display_name,
                    "journal_company": self.rejected_journal_id.company_id.display_name,
                    "company": companies.display_name,
                }
            )

        for check in checks:
            # a check in portfolio is transferred from its journal: the rejected checks journal has to be another one
            if check.current_journal_id == self.rejected_journal_id:
                raise UserError(
                    _("Check '%(check)s' is already in the journal '%(journal)s'.")
                    % {"check": check.name, "journal": self.rejected_journal_id.display_name}
                )
            last_operation = check._get_last_operation()
            if (
                check.payment_method_code != "new_third_party_checks"
                or not check.can_reject
                or last_operation.journal_id == self.rejected_journal_id
            ):
                raise UserError(_("Check '%s' is not a third-party check and cannot be rejected.") % check.name)
            self._reject_check(check)

        # Redirect to check operations view
        return self._open_check_operations(checks)

    def _reject_check(self, check):
        case_type = self._get_case_type(check)
        created_payments = self.env["account.payment"]

        if case_type == "endorsed":
            recovery_payment = self._create_endorsed_recovery_payment(check)
            recovery_payment.action_post()
            created_payments |= recovery_payment
        else:
            # in portfolio or deposited, the check moves to the rejected checks journal with an internal transfer
            bank_payment = self._create_bank_transfer_payment(check, case_type)
            bank_payment.action_post()
            paired = bank_payment.paired_internal_transfer_payment_id
            created_payments |= bank_payment
            if paired:
                created_payments |= paired

        # Unchecked, the check stays in the rejected checks journal, to return it later with Return to Customer
        if not self.return_to_customer:
            return

        customer_payment = self._create_customer_return_payment(check)
        customer_payment.action_post()

        # Ensure customer debit is the last operation by giving it a later operation date
        operation_dates = created_payments.filtered(lambda p: p.l10n_latam_move_check_ids_operation_date).mapped(
            "l10n_latam_move_check_ids_operation_date"
        )
        if operation_dates:
            customer_payment.l10n_latam_move_check_ids_operation_date = max(operation_dates) + timedelta(seconds=3)

    def _rejection_payment_vals(self):
        """Extra vals common to the payments created to register the check movement.

        account_payment_pro (an optional dependency, not in this module's manifest) auto-fills
        to_pay_move_line_ids on new payments with the partner's open debt. These payments only
        register the check movement and must not reconcile existing debt, so we opt out via
        skip_to_pay_autofill. The field only exists when account_payment_pro is installed.
        """
        if "skip_to_pay_autofill" in self.env["account.payment"]._fields:
            return {"skip_to_pay_autofill": True}
        return {}

    def _create_endorsed_recovery_payment(self, check):
        """Case A: Create inbound payment in rejected_journal to recover the check from the endorsee (vendor)."""
        inbound_method = self.rejected_journal_id._get_available_payment_method_lines("inbound").filtered(
            lambda x: x.code == "in_third_party_checks"
        )[:1]
        if not inbound_method:
            raise UserError(
                _(
                    "The journal '%s' needs an inbound payment method of type 'Third Party Check (in)' "
                    "to receive rejected checks from the supplier."
                )
                % self.rejected_journal_id.display_name
            )

        last_operation = check._get_last_operation()
        vendor = last_operation.partner_id if last_operation else check.payment_id.partner_id

        memo = _("Check rejection - recovery from supplier: %s") % check.name
        return self.env["account.payment"].create(
            {
                "date": self.date,
                "amount": check.amount,
                "currency_id": check.currency_id.id,
                "partner_id": vendor.id,
                "payment_type": "inbound",
                "partner_type": "supplier",
                "journal_id": self.rejected_journal_id.id,
                "payment_method_line_id": inbound_method.id,
                "memo": memo,
                "l10n_latam_move_check_ids": [Command.link(check.id)],
                **self._rejection_payment_vals(),
            }
        )

    def _create_bank_transfer_payment(self, check, case_type="deposited"):
        """Cases B and C: Create an outgoing transfer (internal transfer) from the journal that holds the check, a bank
        or a portfolio one, to the rejected_journal."""
        source_journal = check.current_journal_id
        out_method = source_journal._get_available_payment_method_lines("outbound").filtered(
            lambda x: x.code in ("out_third_party_checks", "return_third_party_checks")
        )[:1]
        if not out_method:
            raise UserError(
                _(
                    "The journal '%s' needs an outbound payment method compatible with third-party checks "
                    "(e.g. 'out_third_party_checks') to transfer the rejected check."
                )
                % source_journal.display_name
            )

        in_method = self.rejected_journal_id._get_available_payment_method_lines("inbound").filtered(
            lambda x: x.code == "in_third_party_checks"
        )[:1]
        if not in_method:
            raise UserError(
                _(
                    "The journal '%s' needs an inbound payment method of type 'Third Party Check (in)' "
                    "to receive the transferred rejected check."
                )
                % self.rejected_journal_id.display_name
            )

        if case_type == "on_hand":
            memo = _("Check rejection - portfolio transfer: %s") % check.name
        else:
            memo = _("Check rejection - bank transfer: %s") % check.name
        return self.env["account.payment"].create(
            {
                "date": self.date,
                "amount": check.amount,
                "currency_id": check.currency_id.id,
                "partner_id": self.env.company.partner_id.id,
                "payment_type": "outbound",
                "journal_id": source_journal.id,
                "is_internal_transfer": True,
                "destination_journal_id": self.rejected_journal_id.id,
                "payment_method_line_id": out_method.id,
                "memo": memo,
                "l10n_latam_move_check_ids": [Command.link(check.id)],
                **self._rejection_payment_vals(),
            }
        )

    def _create_customer_return_payment(self, check):
        """Create outbound payment from rejected_journal to return the check to the customer (generates AR debt)."""
        available_outbound_methods = self.rejected_journal_id._get_available_payment_method_lines("outbound")
        return_method = available_outbound_methods.filtered(lambda x: x.code == "return_third_party_checks")[:1]
        if not return_method:
            return_method = available_outbound_methods.filtered(lambda x: x.code == "out_third_party_checks")[:1]
        if not return_method:
            raise UserError(
                _(
                    "The journal '%s' needs an outbound payment method of type 'Return Third Party Check' "
                    "or 'Third Party Check (out)' to return the rejected check to the customer and generate the debt."
                )
                % self.rejected_journal_id.display_name
            )

        customer = check.payment_id.partner_id
        memo = _("Check rejection - customer debit: %s") % check.name
        return self.env["account.payment"].create(
            {
                "date": self.date,
                "amount": check.amount,
                "currency_id": check.currency_id.id,
                "partner_id": customer.id,
                "payment_type": "outbound",
                "partner_type": "customer",
                "journal_id": self.rejected_journal_id.id,
                "payment_method_line_id": return_method.id,
                "memo": memo,
                "l10n_latam_move_check_ids": [Command.link(check.id)],
                "l10n_latam_check_return_debt": self.return_debt,
                **self._rejection_payment_vals(),
            }
        )

    def _open_check_operations(self, checks):
        """Open the check operations view for the rejected checks."""
        # Collect all operations from all processed checks
        all_operations = self.env["account.payment"]
        for check in checks:
            operations = (check.operation_ids + check.payment_id).filtered(
                lambda x: x.state not in ["draft", "canceled"]
            )
            all_operations |= operations

        return {
            "name": _("Check Operations"),
            "type": "ir.actions.act_window",
            "res_model": "account.payment",
            "views": [
                (self.env.ref("l10n_latam_check.view_account_third_party_check_operations_tree").id, "list"),
                (False, "form"),
            ],
            "context": {"create": False},
            "domain": [("id", "in", all_operations.ids)],
        }

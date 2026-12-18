##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from datetime import timedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class AccountCheckRejectWizard(models.TransientModel):
    _name = "account.check.reject.wizard"
    _inherit = "l10n_latam.check.return.mixin"
    _description = "Reject Third Party Check Wizard"

    company_id = fields.Many2one(
        "res.company",
        compute="_compute_company_id",
        help="Company of the checks being rejected. The rejection is always processed within it.",
    )
    rejected_journal_id = fields.Many2one(
        "account.journal",
        string="Rejected Checks Journal",
        domain="[('l10n_latam_rejected_checks', '=', True), ('company_id', '=', company_id)]",
        help="Journal used for rejected third-party checks (e.g. 'Cheques de Terceros Rechazados'). Only the journals "
        "marked as Rejected Checks Journal are offered.",
    )
    return_to_customer = fields.Boolean(
        string="Return to Customer Now",
        default=True,
        help="Return the checks to the customer that gave them, with a debit for their amount. Unchecked, the checks "
        "stay in the rejected checks journal, to return them later with the Return to Customer action.",
    )
    case_description = fields.Char(
        compute="_compute_case_description",
        string="Action Summary",
    )
    missing_rejected_journal = fields.Boolean(
        compute="_compute_missing_rejected_journal",
        help="The company of the checks has no journal marked as Rejected Checks Journal, so none can be chosen.",
    )
    missing_rejected_journal_message = fields.Char(compute="_compute_missing_rejected_journal")
    return_blocked_message = fields.Char(
        compute="_compute_return_blocked_message",
        help="The checks were received in a company the user has no access to, so they cannot be returned to the "
        "customer from here: they only go to the rejected checks journal.",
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
        if "return_to_customer" in fields_list and checks._get_received_without_access():
            res["return_to_customer"] = False
        return res

    @api.depends_context("active_ids")
    def _compute_return_blocked_message(self):
        for rec in self:
            rec.return_blocked_message = rec._get_checks()._get_return_blocked_message()

    @api.depends_context("active_ids")
    def _compute_company_id(self):
        for rec in self:
            rec.company_id = rec._get_checks().company_id[:1]

    @api.depends("company_id")
    def _compute_missing_rejected_journal(self):
        for rec in self:
            rec.missing_rejected_journal = bool(
                self.env["account.journal"]._l10n_latam_check_companies_without_rejected_journal(rec.company_id)
            )
            rec.missing_rejected_journal_message = rec.missing_rejected_journal and rec._get_missing_journal_message()

    def _get_missing_journal_message(self):
        self.ensure_one()
        company = self.company_id
        if company.parent_id:
            # sudo: a user of the branch may have no access to its parent company
            return _(
                '"%(company)s" has no rejected checks journal. Mark "Rejected Checks Journal" on one of its bank or '
                'cash journals, or transfer the checks to "%(parent)s" and reject them there.',
                company=company.display_name,
                parent=company.sudo().parent_id.display_name,
            )
        return _(
            '"%(company)s" has no rejected checks journal. Mark "Rejected Checks Journal" on one of its bank or cash '
            "journals to reject checks.",
            company=company.display_name,
        )

    def action_open_rejected_checks_journals(self):
        return self.env["l10n_latam.check"].action_open_rejected_checks_journals(self.company_id.ids)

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
                # who can return them is said by the warning on top
                if not checks._get_received_without_access():
                    parts.append(
                        _("The checks stay in the rejected checks journal, to return them to the customer later.")
                    )
            rec.case_description = "  ".join(parts) if parts else False

    def _returns_to_customer(self):
        return self.return_to_customer

    @api.depends("return_to_customer")
    def _compute_return_debt_preview(self):
        return super()._compute_return_debt_preview()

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

        # Required in the view only when there is a journal to choose, so the warning button can save the wizard
        if not self.rejected_journal_id:
            raise UserError(
                self.missing_rejected_journal_message
                or _("Mark a journal as Rejected Checks Journal to reject checks.")
            )
        if self.return_to_customer and self.return_blocked_message:
            raise UserError(self.return_blocked_message)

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

        customer_payment = self._create_customer_return_payment(
            check, self.rejected_journal_id, _("Check rejection - customer debit: %s") % check.name
        )
        customer_payment.action_post()

        # Ensure customer debit is the last operation by giving it a later operation date
        operation_dates = created_payments.filtered(lambda p: p.l10n_latam_move_check_ids_operation_date).mapped(
            "l10n_latam_move_check_ids_operation_date"
        )
        if operation_dates:
            customer_payment.l10n_latam_move_check_ids_operation_date = max(operation_dates) + timedelta(seconds=3)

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
                **self._check_payment_vals(),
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
                "partner_id": check.company_id.partner_id.id,
                "payment_type": "outbound",
                "journal_id": source_journal.id,
                # not the one of the journal: a branch can hold checks in a journal shared by its parent company
                "company_id": check.company_id.id,
                "is_internal_transfer": True,
                "destination_journal_id": self.rejected_journal_id.id,
                "payment_method_line_id": out_method.id,
                "memo": memo,
                "l10n_latam_move_check_ids": [Command.link(check.id)],
                **self._check_payment_vals(),
            }
        )

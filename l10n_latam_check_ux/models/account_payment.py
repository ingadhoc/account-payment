from datetime import timedelta

from markupsafe import Markup
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_amount, format_date

# Where the customer owes the returned checks: shared with the return wizards, so each field gets its own
# translatable options
RETURN_DEBT_SELECTION = [
    ("return_receipt", "In the Return Receipt"),
    ("invoice", "Reopen the Invoices"),
]


class AccountPayment(models.Model):
    _inherit = "account.payment"

    has_checks_with_later_operation = fields.Boolean(compute="_compute_has_checks_with_later_operation")

    # No default on purpose: this field means "when this operation was confirmed", so it stays
    # empty while the payment is a draft and it is filled on the first action_post().
    l10n_latam_move_check_ids_operation_date = fields.Datetime(
        string="Operation Date",
    )
    # Not stored: it is only shown on the operations list of a check, and computing it keeps the history labeled
    # without a migration (task 80427)
    l10n_latam_check_operation = fields.Selection(
        selection=[
            ("received", "Received"),
            ("deposit_out", "Deposit (out)"),
            ("deposit_in", "Deposit (in)"),
            ("rejection_out", "Rejection (out)"),
            ("rejection_in", "Rejection (in)"),
            ("transfer_out", "Transfer (out)"),
            ("transfer_in", "Transfer (in)"),
            ("endorsement", "Endorsement"),
            ("returned", "Returned to Customer"),
            ("vendor_recovery", "Recovered from Vendor"),
        ],
        string="Check Operation",
        compute="_compute_l10n_latam_check_operation",
        help="What the payment did with the third party checks it moves.",
    )

    # Where the customer owes the checks returned to them (task 81428)
    l10n_latam_check_return_debt = fields.Selection(
        selection=RETURN_DEBT_SELECTION,
        string="Customer Debt",
        default="return_receipt",
        copy=False,
        help="Where the customer owes the returned checks again. In the Return Receipt: this payment stays open as "
        "the debt. Reopen the Invoices: the invoices the checks had paid are open again, starting from the one with "
        "the latest due date, and this payment is reconciled with the receipt of the checks.",
    )
    l10n_latam_check_reopened_line_ids = fields.Many2many(
        comodel_name="account.move.line",
        relation="account_payment_l10n_latam_check_reopened_line_rel",
        column1="payment_id",
        column2="line_id",
        string="Reopened Debts",
        copy=False,
        help="Debts that this return of checks left open again. If the return goes back to draft, they are "
        "reconciled again with the receipt of the checks.",
    )

    l10n_latam_check_return_preview = fields.Html(
        string="Invoices After the Return",
        compute="_compute_l10n_latam_check_return_preview",
        help="How the invoices the returned checks had paid stay once this return is confirmed.",
    )

    @api.depends(
        "state",
        "date",
        "l10n_latam_check_return_debt",
        "l10n_latam_move_check_ids",
        "payment_type",
        "partner_type",
        "is_internal_transfer",
    )
    def _compute_l10n_latam_check_return_preview(self):
        for rec in self:
            if (
                rec.state != "draft"
                or rec.l10n_latam_check_return_debt != "invoice"
                or not rec._is_l10n_latam_check_return()
            ):
                rec.l10n_latam_check_return_preview = False
                continue
            receipts = rec.l10n_latam_move_check_ids.payment_id
            if len(receipts) != 1:
                rec.l10n_latam_check_return_preview = Markup(
                    "<div class='alert alert-warning mb-0' role='alert'>%s</div>"
                ) % _("To reopen the invoices, return together only checks received in the same receipt.")
                continue
            rec.l10n_latam_check_return_preview = self._l10n_latam_check_reopen_preview(
                {receipts: rec.l10n_latam_move_check_ids._l10n_latam_check_company_amount(rec.date)}
            )

    @api.depends(
        "payment_method_code",
        "l10n_latam_move_check_ids",
        "payment_type",
        "partner_type",
        "is_internal_transfer",
        "journal_id.type",
        "journal_id.l10n_latam_rejected_checks",
        "destination_journal_id.type",
        "destination_journal_id.l10n_latam_rejected_checks",
    )
    def _compute_l10n_latam_check_operation(self):
        for rec in self:
            # A payment moves third party checks when it receives new ones or moves existing ones, own checks are
            # never moved. Not by payment method: the inbound side of a deposit takes the method of the bank
            moves_third_party_checks = (
                rec.payment_method_code == "new_third_party_checks" or rec.l10n_latam_move_check_ids
            )
            rec.l10n_latam_check_operation = (
                rec._get_l10n_latam_check_operation() if moves_third_party_checks else False
            )

    def _get_l10n_latam_check_operation(self):
        self.ensure_one()
        outbound = self.payment_type == "outbound"
        if self.is_internal_transfer:
            # both payments of the transfer are named after where the checks go
            destination = self.destination_journal_id if outbound else self.journal_id
            if destination.l10n_latam_rejected_checks:
                kind = "rejection"
            elif destination.type == "bank":
                kind = "deposit"
            else:
                kind = "transfer"
            return "%s_%s" % (kind, "out" if outbound else "in")
        if self.payment_method_code == "new_third_party_checks":
            return "received"
        if outbound:
            # same criteria as the check state: some journals have no specific "return" method
            return "returned" if self.partner_type == "customer" else "endorsement"
        return "vendor_recovery" if self.partner_type == "supplier" else "received"

    @api.constrains("l10n_latam_move_check_ids_operation_date", "state")
    def _check_last_operation_on_state_change(self):
        """
        Constraint to prevent changing the state of a check operation if it is not the last operation.
        """
        import_file = self.env.context.get("import_file")
        if not import_file:
            return
        for rec in self:
            # Only validate if the payment has checks associated and state is changing
            checks = rec.l10n_latam_move_check_ids | rec.l10n_latam_new_check_ids
            for check in checks:
                last_operation = check._get_last_operation()
                if last_operation and rec != last_operation:
                    raise ValidationError(
                        "You cannot change the state of this operation because it is not the last operation for check %s."
                        % check.name
                    )

    @api.model_create_multi
    def create(self, vals_list):
        payments = super().create(vals_list)
        # The payment register creates payments already confirmed (the core posts the move on create when it
        # gets write_off_line_vals), so they never reach the draft branch of action_post.
        for rec in payments.filtered(
            lambda x: (
                x.state != "draft"
                and not x.l10n_latam_move_check_ids_operation_date
                and (x.l10n_latam_move_check_ids or x.l10n_latam_new_check_ids)
            )
        ):
            rec.l10n_latam_move_check_ids_operation_date = rec._get_check_operation_date()
        return payments

    def action_post(self):
        # nosotros queremos bloquear tmb nros de cheques de terceros que sea unicos
        # para esto chequeamos el campo computado de warnings que ya lo tiene incorporado
        # NOTA: no mandamos todos los warnings de "self" juntos porque podría ser muy verbose (por ej. la
        # leyenda de cheques duplicados en un mismo payment group apareceria varias veces si el cheque está repetido
        # en el mismo payment group)
        for rec in self:
            if rec.l10n_latam_check_warning_msg:
                raise ValidationError("%s" % rec.l10n_latam_check_warning_msg)
            # The chain of a check is the order in which its operations were confirmed, not the
            # order in which they were created: a payment order left in draft for a few days and
            # confirmed last belongs at the end of the chain, otherwise the check it hands over
            # keeps showing as available in the portfolio.
            # Recomputing it on every confirmation does not reorder anything, because action_draft
            # only lets the last operation of the chain go back to draft.
            # action_post can also run on payments that are already confirmed (e.g. the list view
            # confirm action), so only drafts get a new date.
            if rec.state == "draft":
                rec.l10n_latam_move_check_ids_operation_date = rec._get_check_operation_date()

        # Detectar cheques de terceros existentes usados más de una vez dentro del mismo
        # batch de confirmación (ej: bundle confirma dos pagos hijos en draft que tienen
        # el mismo cheque, sin que ninguno lo haya bloqueado antes de postear).
        seen = self.env["l10n_latam.check"]
        for rec in self.filtered("l10n_latam_move_check_ids"):
            repeated = rec.l10n_latam_move_check_ids & seen
            if repeated:
                raise ValidationError(
                    "The same check cannot be confirmed in two payments at the same time: %s"
                    % ", ".join(repeated.mapped("display_name"))
                )
            seen |= rec.l10n_latam_move_check_ids

        # Only the drafts reopen debts: confirming an already confirmed return again must not redo it.
        to_post = self.filtered(lambda x: x.state == "draft")
        # The core unlinks the checks of payments whose method is not for checks, and a bank journal
        # cannot have a checks method. The inbound leg of a check transfer (its paired payment moves
        # the same checks) keeps them anyway, on every confirmation and not only on the wizard one.
        # A payment that kept stale checks after a method change has no such paired payment.
        # The inbound legs go last: posting one moves the check to its journal, and an outbound leg
        # posted in the same batch would then fail its "check still in journal" validation.
        inbound_legs = self.filtered(
            lambda x: (
                x.payment_type == "inbound"
                and x.l10n_latam_move_check_ids
                and x.l10n_latam_move_check_ids == x.paired_internal_transfer_payment_id.l10n_latam_move_check_ids
            )
        )
        others = self - inbound_legs
        if others:
            super(AccountPayment, others).action_post()
        if inbound_legs:
            super(AccountPayment, inbound_legs.with_context(l10n_ar_skip_remove_check=True)).action_post()

        to_post.filtered(
            lambda x: (
                x.move_id.state == "posted"
                and x.l10n_latam_check_return_debt == "invoice"
                and x._is_l10n_latam_check_return()
            )
        )._l10n_latam_check_reopen_debts()

    def _is_l10n_latam_check_return(self):
        """The payment gives third party checks back to the customer that gave them."""
        self.ensure_one()
        return (
            self.payment_type == "outbound"
            and self.partner_type == "customer"
            and not self.is_internal_transfer
            and bool(self.l10n_latam_move_check_ids)
        )

    @api.model
    def _l10n_latam_check_reopen_plan(self, receipt, amount):
        """What returning ``amount`` (company currency) of the checks of ``receipt`` unreconciles (task 81428).

        The receipt is unreconciled from its debts starting from the one with the latest due date, until it frees
        the amount of the return. Whatever the receipt had not applied (an advance) is taken first, without
        reopening anything: the checks had paid that advance. Used both to reopen the debts and to preview it.

        :return: dict with ``receipt_lines``, ``partials`` (to unlink, in order), ``to_free``, ``reopened`` and
            ``error`` (a message when the invoices cannot be reopened, else False).
        """
        currency = receipt.company_currency_id
        receipt_lines = receipt.move_id.line_ids.filtered(
            lambda x: x.account_id.account_type == "asset_receivable" and x.balance < 0
        )
        plan = {
            "receipt_lines": receipt_lines,
            "partials": self.env["account.partial.reconcile"],
            "to_free": amount + sum(receipt_lines.mapped("amount_residual")),
            "reopened": self.env["account.move.line"],
            "error": False,
        }
        if not receipt_lines:
            plan["error"] = _(
                "The receipt %(receipt)s of the checks has no receivable to reconcile the return with: leave the debt "
                "in the return receipt.",
                receipt=receipt.display_name,
            )
            return plan
        partials = receipt_lines.matched_debit_ids
        # the exchange difference entries of the reconciliation are not debts of the customer
        partials = partials.filtered(lambda p: p.debit_move_id.move_id not in partials.exchange_move_id)
        # an earlier return of checks of this receipt that reopened its invoices is not a debt to reopen: it took
        # its share of the receipt, and the invoices it reopened are the ones to keep open
        partials = partials.filtered(
            lambda p: not (
                p.debit_move_id.payment_id.l10n_latam_check_return_debt == "invoice"
                and p.debit_move_id.payment_id._is_l10n_latam_check_return()
            )
        )
        freed = 0.0
        for partial in partials.sorted(
            lambda p: (p.debit_move_id.date_maturity or p.debit_move_id.date, p.id), reverse=True
        ):
            if currency.compare_amounts(freed, plan["to_free"]) >= 0:
                break
            plan["partials"] |= partial
            plan["reopened"] |= partial.debit_move_id
            freed += partial.amount
        if not plan["reopened"] and currency.compare_amounts(plan["to_free"], 0.0) > 0:
            plan["error"] = _(
                "The receipt %(receipt)s of the checks has no invoice left to reopen: leave the debt in the return "
                "receipt.",
                receipt=receipt.display_name,
            )
        return plan

    @api.model
    def _l10n_latam_check_reopen_result(self, plan):
        """Open amount of each reopened debt, now and after the return: {debt line: (now, after)}.

        Mirrors what the reconciliation does with the rest of the receipt: it pays the debts with the oldest due
        date first, so the ones left open are the latest ones.
        """
        currency = plan["receipt_lines"].company_currency_id[:1]
        reopened = plan["reopened"]
        result = {line: [line.amount_residual, line.amount_residual] for line in reopened}
        freed = 0.0
        for partial in plan["partials"]:
            result[partial.debit_move_id][1] += partial.amount
            freed += partial.amount
        to_pay = freed - max(plan["to_free"], 0.0)
        for line in reopened.sorted(lambda x: (x.date_maturity or x.date, x.amount_currency, x.balance)):
            paid = min(to_pay, result[line][1])
            if currency.compare_amounts(paid, 0.0) <= 0:
                break
            result[line][1] -= paid
            to_pay -= paid
        return {line: tuple(amounts) for line, amounts in result.items()}

    @api.model
    def _l10n_latam_check_reopen_preview(self, amount_by_receipt):
        """Read only summary of how the invoices stay if the returned checks reopen them (task 81428).

        :param amount_by_receipt: {receipt: amount returned, in company currency}
        """
        if not amount_by_receipt:
            return False
        errors = []
        rows = []
        advance = False
        for receipt, amount in amount_by_receipt.items():
            plan = self._l10n_latam_check_reopen_plan(receipt, amount)
            if plan["error"]:
                errors.append(plan["error"])
                continue
            if not plan["reopened"]:
                advance = True
            for line, (now, after) in self._l10n_latam_check_reopen_result(plan).items():
                currency = line.company_currency_id
                if currency.is_zero(after):
                    status = _("Paid")
                elif currency.compare_amounts(after, line.balance) >= 0:
                    status = _("Not Paid")
                else:
                    status = _("Partially Paid")
                rows.append(
                    Markup(
                        "<tr><td>%s</td><td>%s</td><td class='text-end'>%s</td><td class='text-end'>%s</td>"
                        "<td>%s</td></tr>"
                    )
                    % (
                        line.move_id.display_name,
                        format_date(self.env, line.date_maturity or line.date),
                        format_amount(self.env, now, currency),
                        format_amount(self.env, after, currency),
                        status,
                    )
                )
        if errors:
            return Markup("<div class='alert alert-warning mb-0' role='alert'>%s</div>") % Markup("<br/>").join(errors)
        preview = Markup()
        if rows:
            preview += Markup(
                "<table class='table table-sm mb-0'><thead><tr><th>%s</th><th>%s</th><th class='text-end'>%s</th>"
                "<th class='text-end'>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>"
            ) % (_("Invoice"), _("Due Date"), _("Open Now"), _("Open After"), _("Status After"), Markup().join(rows))
        if advance:
            preview += Markup("<p class='mb-0'>%s</p>") % _(
                "The checks paid an advance of the receipt: the return takes it and no invoice is reopened."
            )
        return preview

    def _l10n_latam_check_reopen_debts(self):
        """Leave open again the debts the returned checks had paid, instead of the debt of this return (task 81428).

        The return takes the amount freed from the receipt (see ``_l10n_latam_check_reopen_plan``), and the rest of
        the receipt goes back to the debts.
        """
        for rec in self:
            receipt = rec.l10n_latam_move_check_ids.payment_id
            if len(receipt) != 1:
                raise UserError(_("To reopen the invoices, return together only checks received in the same receipt."))
            return_lines = rec.move_id.line_ids.filtered(
                lambda x: x.account_id.account_type == "asset_receivable" and not x.reconciled
            )
            plan = self._l10n_latam_check_reopen_plan(receipt, sum(return_lines.mapped("amount_residual")))
            receipt_lines = plan["receipt_lines"].filtered(lambda x: x.account_id in return_lines.account_id)
            if not return_lines or not receipt_lines:
                raise UserError(
                    _(
                        "The receipt %(receipt)s of the checks has no receivable to reconcile the return with: leave "
                        "the debt in the return receipt.",
                        receipt=receipt.display_name,
                    )
                )
            if plan["error"]:
                raise UserError(plan["error"])
            reopened = plan["reopened"]
            plan["partials"].unlink()
            # the return first, so it takes its whole amount before the debts get the rest of the receipt back
            (return_lines | receipt_lines).filtered(lambda x: not x.reconciled).reconcile()
            if reopened:
                (receipt_lines | reopened).filtered(lambda x: not x.reconciled).reconcile()
            rec.l10n_latam_check_reopened_line_ids = reopened

    def _get_check_operation_date(self):
        """Confirmation date that leaves this payment last in the chain of its checks.

        The date has second precision, so two confirmations in the same second tie, and the id
        tie-break follows the creation order: a payment order drafted before the receipt would land
        first again. Pushing it one second past the last confirmed operation keeps the chain strict.
        """
        self.ensure_one()
        return self._get_checks_operation_date(self.l10n_latam_move_check_ids | self.l10n_latam_new_check_ids)

    @api.model
    def _get_checks_operation_date(self, checks):
        operation_date = fields.Datetime.now()
        for check in checks:
            last_operation_date = check._get_last_operation().l10n_latam_move_check_ids_operation_date
            if last_operation_date:
                operation_date = max(operation_date, last_operation_date + timedelta(seconds=1))
        return operation_date

    def _is_check_transfer(self):
        return self.payment_method_code in ("out_third_party_checks", "return_third_party_checks")

    @api.depends("payment_method_line_id")
    def _compute_available_destination_payment_method_line_ids(self):
        super()._compute_available_destination_payment_method_line_ids()
        for pay in self.filtered("available_destination_payment_method_line_ids"):
            if pay._is_check_transfer():
                pay.available_destination_payment_method_line_ids = (
                    pay.destination_journal_id._get_check_transfer_destination_lines()
                )
            else:
                # a transfer never brings new checks: with that line the paired payment ends up with amount 0
                pay.available_destination_payment_method_line_ids = (
                    pay.available_destination_payment_method_line_ids.filtered(
                        lambda x: x.code != "new_third_party_checks"
                    )
                )

    def _create_paired_internal_transfer_payment(self):
        """
        Two modifications when only when transferring from a third party checks journal:
        1. When a paired transfer is created, the default odoo behavior is to use on the paired transfer the first
        available payment method. If we are transferring to another third party checks journal, then set as payment
        method on the paired transfer 'in_third_party_checks' or 'out_third_party_checks'
        2. On the paired transfer set the l10n_latam_check_id field, this field is needed for the
        l10n_latam_check_operation_ids and also for some warnings and constrains.
        """
        # We evalute if the transfer is creating from de wizard transfer check button with check_deposit_transfer context,
        # in order to not duplicate the transfer when creating the deposit of the check from the wizard.
        # Who already create both payments at once in the _create_payments method.)
        if not self.env.context.get("check_deposit_transfer"):
            third_party_checks = self.filtered(
                lambda x: (
                    x.payment_method_line_id.code
                    in ["in_third_party_checks", "out_third_party_checks", "return_third_party_checks"]
                )
            )
            for rec in third_party_checks:
                dest_payment_method_code = (
                    "in_third_party_checks" if rec.payment_type == "outbound" else "out_third_party_checks"
                )
                dest_payment_method = rec.destination_journal_id.inbound_payment_method_line_ids.filtered(
                    lambda x: x.code == dest_payment_method_code
                )
                if dest_payment_method:
                    super(
                        AccountPayment,
                        rec.with_context(
                            default_payment_method_line_id=dest_payment_method.id,
                            default_l10n_latam_move_check_ids=rec.l10n_latam_move_check_ids,
                        ),
                    )._create_paired_internal_transfer_payment()
                else:
                    super(
                        AccountPayment,
                        rec.with_context(
                            default_l10n_latam_move_check_ids=rec.l10n_latam_move_check_ids,
                        ),
                    )._create_paired_internal_transfer_payment()

                # The paired payment is created with copy() and posted without action_post(), so it
                # inherits this operation date and the id tie-break leaves it last. That is right
                # when this payment is the outbound side. When it is the inbound side, the check
                # ends up in this journal, so this payment has to be the last operation.
                if rec.payment_type == "inbound":
                    rec.write(
                        {
                            "l10n_latam_move_check_ids_operation_date": rec.l10n_latam_move_check_ids_operation_date
                            + timedelta(minutes=1)
                        }
                    )
                rec._get_latam_checks()._compute_current_journal()
                rec._get_latam_checks()._compute_company_id()

                # If the journal belongs to the third-party checks journal, posting the move was incorrectly removing the checks,
                # even though the payment method line is for checks.
                # To fix this, we replicate the same behavior as in Odoo's "transfer check" wizard by setting the proper payment method.
                # An explicit choice by the user wins over this default.
                correct_dest_payment_method = rec.destination_payment_method_line_id or (
                    rec.destination_journal_id.inbound_payment_method_line_ids.filtered(
                        lambda x: x.code == "in_third_party_checks"
                    )
                )
                if correct_dest_payment_method:
                    rec.paired_internal_transfer_payment_id.payment_method_line_id = correct_dest_payment_method
            super(AccountPayment, self - third_party_checks)._create_paired_internal_transfer_payment()

    def _get_reconciled_checks_error(self):
        """No bloquear los cheques propios con débito automático.

        Cuando la cuenta del método de pago de cheques propios no es conciliable (típicamente
        porque es la misma cuenta del diario de liquidez, es decir el banco debita el cheque al
        emitirlo), el cheque nace en ``debited`` y nunca va a salir de ese estado: no hay
        conciliación que lo mueva (ver ``l10n_latam.check._compute_issue_state``). La restricción
        del core existe para no romper la conciliación que debitó o anuló el cheque, así que en
        este caso no aplica y el pago se puede restablecer a borrador o cancelar.
        """
        checks = self.l10n_latam_new_check_ids.filtered(
            lambda check: check.issue_state in ("debited", "voided") and check.outstanding_line_id.account_id.reconcile
        )
        if checks:
            states = dict(checks._fields["issue_state"]._description_selection(self.env))
            raise UserError(
                self.env._(
                    "You can't cancel or re-open a payment with checks if some check has been debited or been voided.\n"
                    "Checks:\n%s",
                    "\n".join(f"* {check.name} ({states[check.issue_state]})" for check in checks),
                )
            )

    @api.depends("l10n_latam_new_check_ids.has_later_operation")
    def _compute_has_checks_with_later_operation(self):
        for rec in self:
            rec.has_checks_with_later_operation = any(rec.l10n_latam_new_check_ids.mapped("has_later_operation"))

    def _get_check_transfer_pairs_to_draft(self):
        """The other payment of each check transfer in self that is still confirmed."""
        # sudo: the other payment may be in a company that is not active
        pairs = self.sudo().filtered(lambda p: p.is_internal_transfer and p.l10n_latam_move_check_ids)
        paired = pairs.paired_internal_transfer_payment_id.filtered(lambda p: p.state not in ("draft", "canceled"))
        return self.browse((paired - self.sudo()).ids)

    def _get_checks_with_later_operation(self):
        """Return ``(payment, check, last_operation)`` for each check moved by a later operation."""
        # Only a confirmed operation after this payment blocks it. A canceled payment is out of the
        # chain, so the last operation can be an earlier one, and a payment canceled without ever
        # being confirmed has no operation date and never blocks.
        blocked = []
        for rec in self:
            if not rec.l10n_latam_move_check_ids_operation_date:
                continue
            rec_key = (rec.l10n_latam_move_check_ids_operation_date, rec._origin.id)
            # sudo and searched: the check fields of the payment leave out the checks that are now in other companies
            checks = (
                self.env["l10n_latam.check"]
                .sudo()
                .search(["|", ("payment_id", "in", rec._origin.ids), ("operation_ids", "in", rec._origin.ids)])
            )
            for check in checks:
                last_operation = check._get_last_operation()
                if (
                    last_operation
                    and last_operation not in self
                    and (last_operation.l10n_latam_move_check_ids_operation_date, last_operation._origin.id) > rec_key
                ):
                    blocked.append((rec, check, last_operation))
        return blocked

    def _get_locked_checks(self):
        """Return ``{check: reason}`` for the checks of this payment that can no longer be edited."""
        self.ensure_one()
        locked = {
            check: f"{_('Transfer') if operation.is_internal_transfer else operation.payment_method_line_id.payment_method_id.name}"
            f" - {operation.display_name}"
            for _payment, check, operation in self._get_checks_with_later_operation()
        }
        for check in self.l10n_latam_new_check_ids.filtered(lambda c: c not in locked):
            if check.issue_state in ("debited", "voided"):
                locked[check] = dict(check._fields["issue_state"]._description_selection(self.env))[check.issue_state]
        return locked

    def _has_withholdings(self):
        self.ensure_one()
        # withholding_line_ids is defined by l10n_ar_tax, which is not a dependency of this module
        if "withholding_line_ids" not in self._fields:
            return False
        # with several payment methods the withholdings live in the main payment, not in the one with the checks
        main = self.main_payment_id if "main_payment_id" in self._fields else self.browse()
        payment = main or self
        # only the withholdings of a payment order lock the checks: those suffered in a receipt do not
        return payment.partner_type == "supplier" and bool(payment.withholding_line_ids)

    def action_edit_checks(self):
        self.ensure_one()
        if not self.l10n_latam_new_check_ids:
            raise UserError(_("This payment has no checks to edit."))
        # saved right away so its lines have an id and the take out / undo buttons of the list can run
        wizard = self.env["account.payment.check.edit.wizard"].with_context(default_payment_id=self.id).create({})
        return {
            "type": "ir.actions.act_window",
            "name": _("Edit Checks"),
            "res_model": "account.payment.check.edit.wizard",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def _l10n_latam_check_counterpart_lines(self):
        self.ensure_one()
        return self.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type in ("liability_payable", "asset_receivable")
            or line.account_id == self.company_id.transfer_account_id
        )

    def _l10n_latam_check_preview_redistribution(self, drop):
        """Preview how lowering the payment by ``drop`` is spread over the debts it is applied to.

        The payment is reconciled again with its debts, and the core takes them by due date, so the
        reduction ends up on the latest ones. Return ``[(debt line, applied now, applied after)]`` for
        the debts whose applied amount changes, or an empty list when it can't be told (several
        counterpart lines, or a debt in another currency than the payment).
        """
        self.ensure_one()
        counterpart = self._l10n_latam_check_counterpart_lines()
        if len(counterpart) != 1:
            return []
        partials = counterpart.matched_debit_ids | counterpart.matched_credit_ids
        debts = (partials.debit_move_id | partials.credit_move_id) - counterpart
        currency = counterpart.currency_id
        if len(debts) < 2 or any(debt.currency_id != currency for debt in debts):
            return []
        applied_now = dict.fromkeys(debts, 0.0)
        for partial in partials:
            if partial.debit_move_id in debts:
                applied_now[partial.debit_move_id] += partial.debit_amount_currency
            else:
                applied_now[partial.credit_move_id] += partial.credit_amount_currency
        # same order as the core when it reconciles (account.move.line, _prepare_reconciliation_plan)
        ordered = debts.sorted(
            key=lambda debt: (
                debt.date_maturity or debt.date,
                debt.currency_id.id,
                debt.amount_currency,
                debt.balance,
            )
        )
        to_apply = abs(counterpart.amount_currency) - drop
        result = []
        for debt in ordered:
            available = abs(debt.amount_residual_currency) + applied_now[debt]
            applied_after = max(min(available, to_apply), 0.0)
            to_apply -= applied_after
            if not currency.is_zero(applied_after - applied_now[debt]):
                result.append((debt, applied_now[debt], applied_after))
        return result

    def _l10n_latam_check_apply_changes(self, checks, removed):
        """Copy the edited checks into the posted entry, drop the removed ones and re-apply the reconciliation."""
        self.ensure_one()
        if removed and not (self.l10n_latam_new_check_ids - removed):
            raise UserError(_("A payment must keep at least one check."))
        new_vals = {
            vals["l10n_latam_check_ids"][0][2][0]: vals
            for vals in self._l10n_latam_check_liquidity_lines()
            if len(vals["l10n_latam_check_ids"][0][2]) == 1
        }
        updates = {}
        for check in checks:
            line = check.outstanding_line_id
            vals = new_vals.get(check.id)
            if not vals or line.move_id != self.move_id:
                continue
            line.write({"name": vals["name"], "date_maturity": vals["date_maturity"]})
            if (vals["amount_currency"], vals["balance"]) != (line.amount_currency, line.balance):
                updates[line] = vals
        removed_lines = removed.outstanding_line_id.filtered(lambda line: line.move_id == self.move_id)
        if not updates and not removed_lines:
            return
        counterpart = self._l10n_latam_check_counterpart_lines()
        if len(counterpart) != 1:
            raise UserError(
                _("The amount of a check can't be changed in a payment with more than one counterpart line.")
            )
        reconciled_with = (
            counterpart.matched_debit_ids.debit_move_id | counterpart.matched_credit_ids.credit_move_id
        ) - (counterpart)
        if reconciled_with:
            counterpart.remove_move_reconcile()
        delta_amount = sum(vals["amount_currency"] - line.amount_currency for line, vals in updates.items())
        delta_balance = sum(vals["balance"] - line.balance for line, vals in updates.items())
        delta_amount -= sum(removed_lines.mapped("amount_currency"))
        delta_balance -= sum(removed_lines.mapped("balance"))
        move = self.move_id
        ctx = {"skip_account_move_synchronization": True, "check_move_validity": False}
        with move._check_balanced({"records": move}):
            for line, vals in updates.items():
                line.with_context(**ctx).write({"amount_currency": vals["amount_currency"], "balance": vals["balance"]})
            counterpart.with_context(**ctx).write(
                {
                    "amount_currency": counterpart.amount_currency - delta_amount,
                    "balance": counterpart.balance - delta_balance,
                }
            )
            removed_lines.with_context(**ctx, force_delete=True).unlink()
        removed.with_context(l10n_latam_check_edit_remove=True).unlink()
        # amount_exact is synced inside the amount compute, which does not trigger what depends on it
        if "amount_exact" in self._fields:
            self.modified(["amount_exact"])
        self._l10n_latam_check_follow_checks_amount()
        if reconciled_with:
            (counterpart + reconciled_with).filtered(lambda line: not line.reconciled).reconcile()

    def _l10n_latam_check_follow_checks_amount(self):
        """Keep the gross amount of a payment with withholdings on its checks.

        Once confirmed, such a payment keeps the amount it was confirmed with (``l10n_ar_tax``), so the new
        amount of the checks does not reach it: the gross one is the checks, the net amount, plus the withholdings.
        """
        self.ensure_one()
        if "withholding_line_ids" not in self._fields or not self.withholding_line_ids:
            return
        gross = self.l10n_latam_checks_amount + sum(self.withholding_line_ids.mapped("amount"))
        if not self.currency_id.is_zero(gross - self.amount):
            # the entry was already rewritten above: syncing it again would rebuild it from the old lines
            self.with_context(skip_account_move_synchronization=True).write({"amount": gross, "amount_exact": gross})

    def _check_no_later_operation(self):
        """Also used to cancel: the core does not see the checks that are now in other companies."""
        super()._check_no_later_operation()
        self.filtered(lambda p: p.state not in ("draft", "canceled"))._raise_checks_with_later_operation()

    def _raise_checks_with_later_operation(self):
        blocked = self._get_checks_with_later_operation()
        if blocked:
            raise ValidationError(
                self.env._(
                    "You can't re-open a payment if its checks have been moved by a later operation. "
                    "Please undo that operation first.\nChecks:\n%s",
                    "\n".join(f"* {check.name}" for _payment, check, _operation in blocked),
                )
            )

    def action_draft(self):
        # A check transfer is undone as a whole: its two payments go back to draft together, whichever one
        # the user started from, so neither of them blocks the other as a later operation.
        paired = self._get_check_transfer_pairs_to_draft()
        if paired:
            companies = paired.sudo().company_id
            no_access = companies - self.env.user.company_ids
            if no_access:
                raise UserError(
                    _(
                        'You do not have access to "%(companies)s", where the other payment of this transfer is: '
                        "someone with access to it has to undo the transfer.",
                        companies='", "'.join(no_access.mapped("display_name")),
                    )
                )
            inactive = companies - self.env.companies
            if inactive:
                raise UserError(
                    _(
                        'Activate "%(companies)s" in the company selector to undo this transfer.',
                        companies='", "'.join(inactive.mapped("display_name")),
                    )
                )
            return (self | paired).action_draft()

        self._raise_checks_with_later_operation()

        reopening = self.filtered("l10n_latam_check_reopened_line_ids")

        super().action_draft()

        # A return that reopened debts gives them their receipt back (task 81428). The reset to draft keeps the
        # reconciliation of the return, so it is removed here. The receipt is taken from the checks and not from that
        # reconciliation, because payment pro has already removed it at this point.
        for rec in reopening:
            return_lines = rec.move_id.line_ids.filtered(lambda x: x.account_id.account_type == "asset_receivable")
            return_lines.matched_credit_ids.unlink()
            receipt_lines = rec.l10n_latam_move_check_ids.payment_id.move_id.line_ids.filtered(
                lambda x: x.account_id in return_lines.account_id and x.balance < 0
            )
            # a debt paid meanwhile by something else stays as it is, and so does the receipt
            (receipt_lines | rec.l10n_latam_check_reopened_line_ids).filtered(lambda x: not x.reconciled).reconcile()
            rec.l10n_latam_check_reopened_line_ids = False

    def _is_latam_check_transfer(self):
        self.ensure_one()
        return super()._is_latam_check_transfer() or (
            self.is_internal_transfer
            and bool(self.l10n_latam_move_check_ids)
            and self.destination_account_id == self.company_id._get_check_transfer_account()
        )

    @api.onchange("destination_journal_id")
    def _onchange_destination_journal_clear_move_checks(self):
        """When destination journal changes on an inbound internal transfer, remove checks
        that are no longer in the (new) destination journal."""
        for rec in self.filtered(
            lambda x: (
                x.is_internal_transfer
                and x.payment_type == "inbound"
                and x.payment_method_code == "in_third_party_checks"
                and x.l10n_latam_move_check_ids
            )
        ):
            invalid = rec.l10n_latam_move_check_ids.filtered(
                lambda c: c.current_journal_id != rec.destination_journal_id
            )
            if invalid:
                rec.l10n_latam_move_check_ids -= invalid

    @api.constrains(
        "is_internal_transfer",
        "payment_type",
        "payment_method_line_id",
        "destination_journal_id",
        "l10n_latam_move_check_ids",
    )
    def _check_inbound_transfer_checks_current_journal(self):
        """Keep server-side behavior aligned with the wizard domain in Odoo.

        For inbound internal transfers receiving third-party checks, all selected checks
        must come from the same current journal: the source journal (`destination_journal_id`).
        """
        for rec in self.filtered(
            lambda x: (
                x.state == "draft"
                and x.is_internal_transfer
                and x.payment_type == "inbound"
                and x.payment_method_line_id.code == "in_third_party_checks"
                and x.destination_journal_id
                and x.l10n_latam_move_check_ids
            )
        ):
            invalid_checks = rec.l10n_latam_move_check_ids.filtered(
                lambda c: c.current_journal_id and c.current_journal_id != rec.destination_journal_id
            )
            if invalid_checks:
                raise ValidationError(
                    "All selected checks must belong to the source journal (%s)."
                    % rec.destination_journal_id.display_name
                )

    def _l10n_latam_check_liquidity_lines(self):
        """Una línea de liquidez por cheque, con su nominal, su vencimiento y su link.

        Cubre lo que `l10n_latam_check` no hace: un core anterior a odoo/odoo@d85e16a arma una sola
        línea, y uno posterior no vincula los cheques de terceros, que acá siguen vinculados porque
        `outstanding_line_id` lo leen reportes y wizards. El balance queda a la cotización del pago;
        la revaluación de `_prepare_move_liquidity_lines` lo ajusta a la del asiento.
        """
        check_suffix = "".join([item[1] for item in self._get_aml_default_display_name_list()])
        line_common_vals = {
            "currency_id": self.currency_id.id,
            "partner_id": self.partner_id.id,
            "account_id": self.outstanding_account_id.id,
        }
        liquidity_vals = []
        for check in self.l10n_latam_new_check_ids | self.l10n_latam_move_check_ids:
            liquidity_amount = check.amount if self.payment_type == "inbound" else -check.amount
            liquidity_vals.append(
                {
                    "name": _("Check %(check_number)s - %(suffix)s", check_number=check.name, suffix=check_suffix),
                    "date_maturity": check.payment_date,
                    "amount_currency": liquidity_amount,
                    "balance": self.currency_id._convert(
                        liquidity_amount, self.company_currency_id, self.company_id, self.date
                    ),
                    "l10n_latam_check_ids": [Command.set(check.ids)],
                    **line_common_vals,
                }
            )
        return liquidity_vals

    def _l10n_latam_check_unlink_split_move(self):
        """Reemplaza al core sin llamar a super.

        El core le borra ``outstanding_line_id`` al cheque cuya línea está en el asiento del pago, y
        con una línea por cheque esa es siempre su línea: al volver a confirmar quedaría desvinculado.
        Acá se conserva. Lo único que se desarma es el split move de los pagos confirmados con el
        esquema anterior, que si no queda confirmado y huérfano con el importe en la cuenta outstanding.
        """
        self.ensure_one()
        for check in self.l10n_latam_new_check_ids:
            if not check.outstanding_line_id or self.move_id == check.outstanding_line_id.move_id:
                continue
            check.outstanding_line_id.move_id.button_draft()
            check.outstanding_line_id.move_id.unlink()

    def _synchronize_to_moves(self, changed_fields):
        """Base bloquea escribir ``amount`` cuando el asiento tiene más de una línea de liquidez, y
        los pagos con cheques tienen una por cheque: se saca del set y el mapeo lo sigue haciendo
        base. Si ``amount`` es el único campo escrito no se re-sincroniza nada, inocuo porque se
        recalcula desde los cheques."""
        with_checks = self.filtered(lambda x: x.l10n_latam_new_check_ids or x.l10n_latam_move_check_ids)
        super(AccountPayment, self - with_checks)._synchronize_to_moves(changed_fields)
        if with_checks:
            super(AccountPayment, with_checks)._synchronize_to_moves(
                tuple(field for field in changed_fields if field != "amount")
            )

    @api.model
    def _get_trigger_fields_to_synchronize(self):
        """Sin ``amount`` en el set de arriba, sacar un cheque de terceros existente tiene que
        disparar la sincronización por sí solo: si no, el asiento conserva la línea del cheque
        quitado y la contrapartida por el importe anterior."""
        return super()._get_trigger_fields_to_synchronize() + ("l10n_latam_move_check_ids",)

    def _prepare_paired_payment_values(self):
        """Override to validate check payment method combinations on internal transfers.

        Rules:
        - Third-party check outbounds must pair with third-party check inbounds
        - Non-check payment methods cannot pair with check methods (except the above)
        - Check outbound methods cannot be paired destinations
        """
        vals = super()._prepare_paired_payment_values()
        if not self.is_internal_transfer:
            return vals

        paired_method_code = (
            self.env["account.payment.method.line"].browse(vals.get("payment_method_line_id")).code
            if vals.get("payment_method_line_id")
            else None
        )
        source_method_code = self.payment_method_line_id.code

        # Valid check method codes
        check_inbound_codes = {"in_third_party_checks", "new_third_party_checks"}
        check_outbound_codes = {"out_third_party_checks", "return_third_party_checks", "own_checks"}
        all_check_codes = check_inbound_codes | check_outbound_codes

        # Rule 1: Outbound third-party checks must pair with inbound third-party checks
        if source_method_code == "out_third_party_checks":
            if paired_method_code not in ["in_third_party_checks", "manual", "new_third_party_checks"]:
                raise ValidationError(
                    "When transferring third-party checks out (source: '%s'), "
                    "the destination journal must have the 'Third Party Checks' inbound method. "
                    "Please select a different destination journal." % self.payment_method_line_id.name
                )

        # Rule 2: Non-third-party-check outbounds cannot pair with any check method
        elif (
            source_method_code not in ["out_third_party_checks", "return_third_party_checks"]
            and paired_method_code in all_check_codes
        ):
            raise ValidationError(
                "The payment method '%s' cannot be paired with a check payment method. "
                "To transfer checks, use a third-party checks journal as the source. "
                "Please select a different destination journal."
                % (
                    self.env["account.payment.method.line"].browse(vals.get("payment_method_line_id")).name
                    if vals.get("payment_method_line_id")
                    else "None"
                )
            )

        # Rule 3: Check outbound methods cannot be on the paired (destination) side
        # (This catches edge cases where config might slip through)
        if paired_method_code in check_outbound_codes:
            raise ValidationError(
                "Outbound check methods (%s) are not allowed on the destination journal. "
                "Please configure the destination journal with appropriate inbound payment methods."
                % (
                    self.env["account.payment.method.line"].browse(vals.get("payment_method_line_id")).name
                    if vals.get("payment_method_line_id")
                    else "None"
                )
            )

        return vals

    def _prepare_move_liquidity_lines(self, default_values):
        """Valúa todos los cheques a la cotización que el asiento ya dio por buena.

        `l10n_latam_check` convierte cada cheque a la cotización de su propia fecha de vencimiento y
        descarta el balance que recibe acá, que es el que la contrapartida ya usó — la cotización del
        pago, o la que llegó como `force_balance`. Con dos cotizaciones en el mismo asiento no cierra:
        "El asiento no está balanceado" al confirmar (ticket 123832, BUG-2 de la task 70884).

        La cotización se deduce de `balance` sobre el importe del pago, NO del par
        balance/amount_currency: con retenciones ese par llega neteado, y en `amount_currency` el core
        le resta importes que pueden venir en otra moneda. Del balance, en cambio, la retención se
        recupera sumándola de vuelta: es una cifra en moneda de compañía y no mezcla nada.

        Se deduce en vez de llamar a `_convert` por línea justamente para honrar el balance que llegó,
        venga de la fecha del pago o forzado, y para no pagar una consulta de cotización por cheque.

        El origen está en `l10n_latam_check._prepare_move_liquidity_lines`, que entró a odoo/odoo
        19.0 con d85e16a y sigue convirtiendo por la fecha de cada cheque. Ojo al limpiarlo: el día
        que el origen respete el balance que entrega, esto queda inocuo pero sigue decidiendo dónde
        cae el resto del redondeo, así que no es un borrado a ciegas.
        """
        lines = super()._prepare_move_liquidity_lines(default_values)
        checks = self.l10n_latam_new_check_ids | self.l10n_latam_move_check_ids
        if not checks:
            return lines
        if len(lines) != len(checks) or not all(line.get("l10n_latam_check_ids") for line in lines):
            # core anterior a d85e16a (una sola línea) o cheques de terceros sin vincular
            lines = self._l10n_latam_check_liquidity_lines()
        if not self.amount:
            return lines

        balance = default_values["balance"]
        if not self.currency_id.is_zero(abs(default_values["amount_currency"]) - abs(self.amount)):
            # el importe llegó neteado: el core ya le restó las retenciones al balance
            # (`liquidity_balance -= withholding_balance`), así que se las devolvemos para
            # recuperar la cotización con la que se armó el asiento.
            balance += sum(line["balance"] for line in self._prepare_move_withholding_lines({}))

        rate = abs(balance) / abs(self.amount)
        for line in lines:
            line["balance"] = self.company_currency_id.round(line["amount_currency"] * rate)
        return lines

    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        """La contrapartida se arma desde las líneas que quedaron en el asiento.

        El core la calcula desde un único balance de liquidez, que con cheques no existe: son N
        líneas, cada una redondeada por su cuenta, y con retenciones ese balance además llega neteado
        mientras los cheques van por su importe completo. Sumar lo que realmente quedó —cheques,
        write-off y retenciones— es lo único que cierra en los dos casos.

        `account_payment_pro` hace esta misma cuenta detrás de `use_payment_pro`: si la fórmula
        cambia, hay que cambiarla en los dos lados hasta que viva en `account_ux`.
        """
        res = super()._prepare_move_lines_per_type(write_off_line_vals=write_off_line_vals, force_balance=force_balance)
        liquidity_lines = res["liquidity_lines"]
        if not liquidity_lines or not liquidity_lines[0].get("l10n_latam_check_ids"):
            return res
        counterpart_lines = res["counterpart_lines"]
        if not counterpart_lines:
            return res

        counterpart_lines[0]["balance"] = -sum(
            line["balance"] for key in ("liquidity_lines", "write_off_lines", "withholding_lines") for line in res[key]
        )
        if counterpart_lines[0].get("currency_id") == self.company_currency_id.id:
            # La contrapartida quedó en moneda de compañía: ahí nominal y balance son la misma
            # cifra, y el nominal lo dejó quien calculó el balance anterior. Sin espejarlo, el ORM
            # redondea el nominal viejo, deriva el balance de él y el asiento vuelve a no cerrar.
            counterpart_lines[0]["amount_currency"] = counterpart_lines[0]["balance"]
        return res

    def _get_duplicated_check_msg(self, checks_names):
        return _(
            "Other checks were found with same number, issuer and bank. Please double check you are not "
            "encoding the same check more than once. List of other payments/checks: %s",
            checks_names,
        )

    @api.depends("l10n_latam_new_check_ids.bank_id", "l10n_latam_move_check_ids.bank_id")
    def _compute_l10n_latam_check_warning_msg(self):
        """The core looks for duplicated third party checks by bank account, so two endorsed checks
        without account are taken as the same check. Its message is replaced by one that compares the
        bank, as in 19.0; the rest of the messages are kept."""
        super()._compute_l10n_latam_check_warning_msg()
        # Same text as the core message: without the list of checks, it is the start of it
        core_duplicated_msg = self._get_duplicated_check_msg("")
        for rec in self.filtered(
            lambda x: x._is_latam_check_payment() and x.payment_method_code == "new_third_party_checks"
        ):
            msgs = [
                msg
                for msg in (rec.l10n_latam_check_warning_msg or "").removeprefix("* ").split("\n* ")
                if msg and not msg.startswith(core_duplicated_msg)
            ]
            same_checks = self.env["l10n_latam.check"]
            for check in rec.l10n_latam_new_check_ids.filtered(
                lambda x: x.name and x.payment_method_line_id.code == "new_third_party_checks" and x.issuer_vat
            ):
                same_checks += same_checks.search(
                    [
                        ("payment_id.company_id", "=", rec.company_id.id),
                        ("issuer_vat", "=", check.issuer_vat),
                        ("name", "=", check.name),
                        ("bank_id", "=", check.bank_id.id),
                        ("payment_id.state", "not in", ["draft", "canceled"]),
                        ("id", "!=", check._origin.id),
                    ],
                    limit=1,
                )
            if same_checks:
                msgs.append(rec._get_duplicated_check_msg(", ".join(same_checks.mapped("display_name"))))
            rec.l10n_latam_check_warning_msg = msgs and "* %s" % "\n* ".join(msgs) or False

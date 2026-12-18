##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from markupsafe import Markup
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount, format_date

EDITABLE_FIELDS = ("name", "bank_id", "payment_date", "issuer_vat", "bank_account_id", "amount")


class AccountPaymentCheckEditWizard(models.TransientModel):
    _name = "account.payment.check.edit.wizard"
    _description = "Edit the checks of a confirmed payment"

    payment_id = fields.Many2one("account.payment", required=True, readonly=True)
    line_ids = fields.One2many("account.payment.check.edit.wizard.line", "wizard_id", string="All checks")
    # the same lines in two lists: the ones that stay and the ones to take out of the payment
    kept_line_ids = fields.One2many(
        "account.payment.check.edit.wizard.line", "wizard_id", domain=[("remove", "=", False)], string="Checks"
    )
    removed_line_ids = fields.One2many(
        "account.payment.check.edit.wizard.line",
        "wizard_id",
        domain=[("remove", "=", True)],
        string="Checks to take out",
    )
    has_withholdings = fields.Boolean(compute="_compute_has_withholdings")
    spreads_over_debts = fields.Boolean(compute="_compute_spreads_over_debts")
    # a payment applied with a breakdown has one counterpart line per debt: the core can't redo it as a whole
    has_split_counterpart = fields.Boolean(compute="_compute_has_split_counterpart")
    amount_locked = fields.Boolean(compute="_compute_amount_locked")
    amount_changed = fields.Boolean(compute="_compute_amount_changed")
    has_locked_checks = fields.Boolean(compute="_compute_has_locked_checks")
    has_removed_checks = fields.Boolean(compute="_compute_has_removed_checks")

    @api.depends("payment_id")
    def _compute_has_withholdings(self):
        for wizard in self:
            wizard.has_withholdings = bool(wizard.payment_id) and wizard.payment_id._has_withholdings()

    @api.depends("payment_id")
    def _compute_has_split_counterpart(self):
        for wizard in self:
            payment = wizard.payment_id
            wizard.has_split_counterpart = (
                bool(payment.move_id) and len(payment._l10n_latam_check_counterpart_lines()) > 1
            )

    @api.depends("has_withholdings", "has_split_counterpart")
    def _compute_amount_locked(self):
        for wizard in self:
            wizard.amount_locked = wizard.has_withholdings or wizard.has_split_counterpart

    @api.depends("kept_line_ids.amount", "removed_line_ids")
    def _compute_spreads_over_debts(self):
        for wizard in self:
            payment = wizard.payment_id
            # the form only loads the two lists, so it is read from them and not from line_ids
            lines = wizard.kept_line_ids | wizard.removed_line_ids
            drop = sum(line.check_id.amount for line in lines) - sum(wizard.kept_line_ids.mapped("amount"))
            wizard.spreads_over_debts = (
                bool(payment.move_id)
                and payment.currency_id.compare_amounts(drop, 0.0) > 0
                and bool(payment._l10n_latam_check_preview_redistribution(drop))
            )

    @api.depends("line_ids.lock_reason")
    def _compute_has_locked_checks(self):
        for wizard in self:
            wizard.has_locked_checks = any(wizard.line_ids.mapped("lock_reason"))

    @api.depends("removed_line_ids")
    def _compute_has_removed_checks(self):
        for wizard in self:
            wizard.has_removed_checks = bool(wizard.removed_line_ids)

    @api.depends("kept_line_ids.amount_changed")
    def _compute_amount_changed(self):
        for wizard in self:
            wizard.amount_changed = any(wizard.kept_line_ids.mapped("amount_changed"))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        payment = self.env["account.payment"].browse(
            res.get("payment_id") or self.env.context.get("default_payment_id")
        )
        if not payment:
            return res
        res["payment_id"] = payment.id
        locked = payment._get_locked_checks()
        res["line_ids"] = [
            Command.create(
                {
                    "check_id": check.id,
                    "name": check.name,
                    "bank_id": check.bank_id.id,
                    "payment_date": check.payment_date,
                    "issuer_vat": check.issuer_vat,
                    "bank_account_id": check.bank_account_id.id,
                    "amount": check.amount,
                    "lock_reason": locked.get(check, False),
                }
            )
            for check in payment.l10n_latam_new_check_ids
        ]
        return res

    def action_confirm(self):
        self.ensure_one()
        payment = self.payment_id
        if payment.state in ("draft", "canceled"):
            raise UserError(_("Only the checks of a confirmed payment can be edited here."))
        locked = payment._get_locked_checks()
        has_withholdings = payment._has_withholdings()
        changes = self.env["l10n_latam.check"]
        removed = self.env["l10n_latam.check"]
        notes = []
        drop = 0.0
        for line in self.line_ids:
            check = line.check_id
            vals = {field: line[field] for field in EDITABLE_FIELDS if line[field] != check[field]}
            if not (line.remove or vals):
                continue
            if check in locked and (line.remove or "amount" in vals):
                raise UserError(
                    _(
                        "The amount of check %(check)s can't be changed and it can't be taken out of the payment: %(reason)s",
                        check=check.display_name,
                        reason=locked[check],
                    )
                )
            if has_withholdings and (line.remove or "amount" in vals):
                raise UserError(
                    _("The amount of the checks can't be changed or taken out of the payment when it has withholdings.")
                )
            if self.has_split_counterpart and (line.remove or "amount" in vals):
                raise UserError(
                    _(
                        "The amount of the checks can't be changed or taken out of the payment when it is applied "
                        "to its documents with a breakdown."
                    )
                )
            if line.remove:
                notes.append(
                    _(
                        "Check %(number)s taken out of the payment (amount %(amount)s)",
                        number=check.name,
                        amount=self._format_value("amount", check.amount),
                    )
                )
                removed |= check
                drop += check.amount
            else:
                notes.append(self._describe_changes(check, vals))
                drop += check.amount - vals.get("amount", check.amount)
                check.write(vals)
                changes |= check
        # before applying: it reads the reconciliation that the change is about to redo
        redistribution = self._describe_redistribution(drop)
        payment._l10n_latam_check_apply_changes(changes, removed)
        self._post_edit_note(notes, redistribution)
        return {"type": "ir.actions.act_window_close"}

    def _format_value(self, field, value):
        if isinstance(value, models.BaseModel):
            return value.display_name or "-"
        if field == "amount":
            return format_amount(self.env, value, self.payment_id.currency_id)
        if field == "payment_date":
            return format_date(self.env, value) if value else "-"
        return value or "-"

    def _describe_changes(self, check, vals):
        changes = ", ".join(
            _(
                "%(field)s: %(old)s → %(new)s",
                field=check._fields[field]._description_string(self.env),
                old=self._format_value(field, check[field]),
                new=self._format_value(field, new_value),
            )
            for field, new_value in vals.items()
        )
        return _("Check %(number)s: %(changes)s", number=check.name, changes=changes)

    def _describe_redistribution(self, drop):
        """Tell how a lower payment was spread over its documents, as the core applies it by due date."""
        payment = self.payment_id
        if payment.currency_id.compare_amounts(drop, 0.0) <= 0:
            return False
        changes = payment._l10n_latam_check_preview_redistribution(drop)
        if not changes:
            return False
        cell = Markup('style="padding: 0 12px"')
        number_cell = Markup('style="padding: 0 12px; white-space: nowrap"')
        amount_cell = Markup('style="padding: 0 12px; text-align: right"')
        rows = Markup("").join(
            Markup("<tr><td %s>%s</td><td %s>%s</td><td %s>%s</td><td %s>%s</td></tr>")
            % (
                number_cell,
                debt.move_id.name,
                cell,
                format_date(self.env, debt.date_maturity or debt.date),
                amount_cell,
                self._format_value("amount", applied_now),
                amount_cell,
                self._format_value("amount", applied_after),
            )
            for debt, applied_now, applied_after in changes
        )
        return Markup(
            "<p>%s</p><table><thead><tr><th %s>%s</th><th %s>%s</th><th %s>%s</th><th %s>%s</th></tr></thead>"
            "<tbody>%s</tbody></table>"
        ) % (
            _(
                "The payment went down by %(amount)s and was applied again to its documents from the earliest "
                "due date:",
                amount=self._format_value("amount", drop),
            ),
            cell,
            _("Document"),
            cell,
            _("Due"),
            amount_cell,
            _("Before"),
            amount_cell,
            _("After"),
            rows,
        )

    def _post_edit_note(self, notes, redistribution=False):
        notes = [note for note in notes if note]
        if not notes:
            return
        body = Markup("<p>%s</p><ul>%s</ul>") % (
            _("Checks edited with Edit Checks:"),
            Markup("").join(Markup("<li>%s</li>") % note for note in notes),
        )
        if redistribution:
            body += redistribution
        payments = self.payment_id
        if "main_payment_id" in payments._fields:
            payments |= payments.main_payment_id
        for payment in payments:
            payment.message_post(body=body, subtype_xmlid="mail.mt_note")


class AccountPaymentCheckEditWizardLine(models.TransientModel):
    _name = "account.payment.check.edit.wizard.line"
    _description = "Check of the edit checks wizard"

    wizard_id = fields.Many2one("account.payment.check.edit.wizard", required=True, ondelete="cascade")
    check_id = fields.Many2one("l10n_latam.check", required=True)
    remove = fields.Boolean()
    lock_reason = fields.Char(readonly=True)
    has_later_operation = fields.Boolean(related="check_id.has_later_operation")
    can_remove = fields.Boolean(compute="_compute_can_remove")
    name = fields.Char(string="Number")
    bank_id = fields.Many2one("res.bank", string="Bank")
    payment_date = fields.Date()
    issuer_vat = fields.Char(string="Issuer VAT")
    bank_account_id = fields.Many2one("res.partner.bank", string="Bank Account")
    is_third_party = fields.Boolean(compute="_compute_is_third_party")
    currency_id = fields.Many2one(related="wizard_id.payment_id.currency_id")
    amount = fields.Monetary(currency_field="currency_id")
    amount_changed = fields.Boolean(compute="_compute_amount_changed")

    @api.depends("lock_reason", "wizard_id.amount_locked")
    def _compute_can_remove(self):
        for line in self:
            line.can_remove = not line.lock_reason and not line.wizard_id.amount_locked

    @api.depends("amount", "check_id")
    def _compute_amount_changed(self):
        for line in self:
            line.amount_changed = bool(line.check_id) and line.amount != line.check_id.amount

    @api.depends("check_id")
    def _compute_is_third_party(self):
        for line in self:
            line.is_third_party = line.check_id.payment_method_line_id.code == "new_third_party_checks"

    @api.onchange("bank_id")
    def _onchange_bank_id(self):
        for line in self.filtered("is_third_party"):
            line.bank_account_id = line.check_id.partner_id.bank_ids.filtered(lambda a: a.bank_id == line.bank_id)[:1]

    def button_open_check_operations(self):
        self.ensure_one()
        return self.check_id.button_open_check_operations()

    def action_remove(self):
        self.write({"remove": True})
        return self._reopen_wizard()

    def action_undo_remove(self):
        self.write({"remove": False})
        return self._reopen_wizard()

    def _reopen_wizard(self):
        # a button that returns no action closes the dialog
        return {
            "type": "ir.actions.act_window",
            "name": _("Edit Checks"),
            "res_model": "account.payment.check.edit.wizard",
            "res_id": self.wizard_id.id,
            "view_mode": "form",
            "target": "new",
        }

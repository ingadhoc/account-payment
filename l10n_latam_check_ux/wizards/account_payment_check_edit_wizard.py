##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError

EDITABLE_FIELDS = ("name", "bank_id", "payment_date", "amount")


class AccountPaymentCheckEditWizard(models.TransientModel):
    _name = "account.payment.check.edit.wizard"
    _description = "Edit the checks of a confirmed payment"

    payment_id = fields.Many2one("account.payment", required=True, readonly=True)
    line_ids = fields.One2many("account.payment.check.edit.wizard.line", "wizard_id", string="Checks")
    has_withholdings = fields.Boolean(compute="_compute_has_withholdings")
    amount_changed = fields.Boolean(compute="_compute_amount_changed")
    has_locked_checks = fields.Boolean(compute="_compute_has_locked_checks")

    @api.depends("payment_id")
    def _compute_has_withholdings(self):
        for wizard in self:
            wizard.has_withholdings = bool(wizard.payment_id) and wizard.payment_id._has_withholdings()

    @api.depends("line_ids.lock_reason")
    def _compute_has_locked_checks(self):
        for wizard in self:
            wizard.has_locked_checks = any(wizard.line_ids.mapped("lock_reason"))

    @api.depends("line_ids.amount_changed")
    def _compute_amount_changed(self):
        for wizard in self:
            wizard.amount_changed = any(wizard.line_ids.mapped("amount_changed"))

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
        for line in self.line_ids:
            check = line.check_id
            vals = {field: line[field] for field in EDITABLE_FIELDS if line[field] != check[field]}
            if not (line.remove or vals):
                continue
            if check in locked:
                raise UserError(
                    _(
                        "Check %(check)s can't be edited or taken out of the payment: %(reason)s",
                        check=check.display_name,
                        reason=locked[check],
                    )
                )
            if has_withholdings and (line.remove or "amount" in vals):
                raise UserError(
                    _("The amount of the checks can't be changed or taken out of the payment when it has withholdings.")
                )
            if line.remove:
                removed |= check
            else:
                check.write(vals)
                changes |= check
        payment._l10n_latam_check_apply_changes(changes, removed)
        return {"type": "ir.actions.act_window_close"}


class AccountPaymentCheckEditWizardLine(models.TransientModel):
    _name = "account.payment.check.edit.wizard.line"
    _description = "Check of the edit checks wizard"

    wizard_id = fields.Many2one("account.payment.check.edit.wizard", required=True, ondelete="cascade")
    check_id = fields.Many2one("l10n_latam.check", required=True)
    remove = fields.Boolean()
    lock_reason = fields.Char(readonly=True)
    name = fields.Char(string="Number")
    bank_id = fields.Many2one("res.bank", string="Bank")
    payment_date = fields.Date()
    currency_id = fields.Many2one(related="wizard_id.payment_id.currency_id")
    amount = fields.Monetary(currency_field="currency_id")
    amount_changed = fields.Boolean(compute="_compute_amount_changed")

    @api.depends("amount", "check_id")
    def _compute_amount_changed(self):
        for line in self:
            line.amount_changed = bool(line.check_id) and line.amount != line.check_id.amount

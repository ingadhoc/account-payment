from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    breakdown_ids = fields.One2many(
        "account.payment.breakdown",
        "payment_id",
        string="Breakdown",
        copy=False,
    )
    use_breakdown = fields.Boolean(
        copy=False,
        help="Shows in the debts the column to type how much of the payment goes to each one.",
    )
    breakdown_available = fields.Boolean(compute="_compute_breakdown_available")
    breakdown_total = fields.Monetary(
        currency_field="counterpart_currency_id",
        compute="_compute_breakdown_difference",
    )
    breakdown_difference = fields.Monetary(
        currency_field="counterpart_currency_id",
        compute="_compute_breakdown_difference",
        help="Payment amount minus the amounts allocated in the breakdown.",
    )
    breakdown_mismatch = fields.Boolean(compute="_compute_breakdown_difference")
    # The form sends it back on every onchange: it tells typing an amount apart from changing the debts.
    breakdown_debts_key = fields.Char(compute="_compute_breakdown_debts_key")

    @api.depends(
        "state",
        "use_payment_pro",
        "is_internal_transfer",
        "payment_type",
        "payment_method_line_id",
        "to_pay_move_line_ids.amount_residual",
    )
    def _compute_breakdown_available(self):
        for payment in self:
            payment.breakdown_available = (
                payment.state == "draft"
                and payment.use_payment_pro
                and not payment.is_internal_transfer
                and not payment._is_in_payment_bundle()
                and bool(payment._get_breakdown_debts())
            )

    @api.depends("to_pay_move_line_ids")
    def _compute_breakdown_debts_key(self):
        for payment in self:
            payment.breakdown_debts_key = self._get_breakdown_debts_key(payment.to_pay_move_line_ids._origin.ids)

    @api.model
    def _get_breakdown_debts_key(self, debt_ids):
        return ",".join(str(debt_id) for debt_id in sorted(debt_ids))

    @api.depends(
        "breakdown_ids.amount",
        "to_pay_move_line_ids.breakdown_amount",
        "payment_total",
        "counterpart_currency_id",
        "destination_currency_id",
        "counterpart_currency_amount",
        "accounting_rate",
    )
    def _compute_breakdown_difference(self):
        for payment in self:
            debts = payment.to_pay_move_line_ids.with_context(breakdown_payment_id=payment._origin.id)
            payment.breakdown_total = sum(debts.mapped("breakdown_amount"))
            payment.breakdown_difference = (
                payment._get_amount_to_break_down() - payment.breakdown_total if payment.breakdown_total else 0.0
            )
            payment.breakdown_mismatch = bool(payment.counterpart_currency_id) and not (
                payment.counterpart_currency_id.is_zero(payment.breakdown_difference)
            )

    def _get_amount_to_break_down(self):
        """The payment total in the currency of the debts, as the counterpart line of the entry carries it.

        payment_total is in the company currency when the company reconciles in it.
        """
        self.ensure_one()
        currency = self.counterpart_currency_id
        if currency in (self.destination_currency_id, self.company_currency_id):
            return self.payment_total
        # Same amounts as _prepare_move_lines_per_type
        if currency == self.currency_id:
            return currency.round(self.payment_total * self.accounting_rate)
        return self.counterpart_currency_amount

    def _is_in_payment_bundle(self):
        """The debts are in the main payment of a bundle, but the money is in the entries of the linked ones."""
        self.ensure_one()
        # l10n_ar_payment_bundle is not a dependency
        return "is_main_payment" in self._fields and bool(self.is_main_payment or self.main_payment_id)

    def _get_breakdown_debts(self):
        """Return the selected lines that represent payable debts in the direction of the payment."""
        self.ensure_one()
        if self.payment_type == "inbound":
            return self.to_pay_move_line_ids.filtered(lambda line: line.amount_residual > 0)
        return self.to_pay_move_line_ids.filtered(lambda line: line.amount_residual < 0)

    def _get_breakdown_unavailable_reason(self):
        """Return why the amount of this payment can't be broken down, or False when it can."""
        self.ensure_one()
        if self.state != "draft":
            return _("Only draft payments can be broken down.")
        if not self.use_payment_pro or self.is_internal_transfer:
            return _("Only payments to a partner that use Payment Pro can be broken down.")
        if self._is_in_payment_bundle():
            return _("Multiple payments can't be broken down yet.")
        if not self._get_breakdown_debts():
            return _("Select the debts to pay first.")
        if self._applies_early_discount():
            return _(
                "The amount can't be broken down while the payment applies an early payment discount. "
                "Exclude the discount to break it down."
            )
        return False

    def _applies_early_discount(self):
        """The early discount spreads the payment by due date, so it would go to debts the breakdown does not pay."""
        self.ensure_one()
        # account_payment_early_discount is not a dependency
        return (
            "early_discount_available" in self._fields and self.early_discount_available and self.early_discount_apply
        )

    def _get_breakdown_label(self):
        """Name the payment in a message: a draft payment has no number yet."""
        self.ensure_one()
        if self.name and self.name != "/":
            return self.name
        return f"{self.partner_id.display_name} ({self.currency_id.format(self.amount)})"

    def _check_breakdown(self):
        """Block the posting of a payment whose breakdown no longer matches the payment."""
        for payment in self.filtered("breakdown_ids"):
            currency = payment.counterpart_currency_id
            label = payment._get_breakdown_label()
            # The payment method may change after breaking down.
            if payment._is_in_payment_bundle():
                raise UserError(
                    _(
                        "%(payment)s has a breakdown, but multiple payments can't be broken down yet. "
                        "Remove the breakdown.",
                        payment=label,
                    )
                )
            # The discount may show up after breaking down, by changing the date or the debts.
            if payment._applies_early_discount():
                raise UserError(
                    _(
                        "%(payment)s has a breakdown and applies an early payment discount. "
                        "Exclude the discount or remove the breakdown.",
                        payment=label,
                    )
                )
            if payment.breakdown_mismatch:
                raise UserError(
                    _(
                        "The breakdown of %(payment)s does not add up to the payment amount. Difference: %(difference)s",
                        payment=label,
                        difference=currency.format(payment.breakdown_difference),
                    )
                )
            if not_selected := payment.breakdown_ids.move_line_id - payment._get_breakdown_debts():
                raise UserError(
                    _(
                        "The breakdown of %(payment)s has debts that are no longer selected: %(debts)s. "
                        "Break down the amount again.",
                        payment=label,
                        debts=", ".join(not_selected.move_id.mapped("display_name")),
                    )
                )
            # Until it is decided whether the excess becomes an advance, a debt can't receive more than it owes.
            exceeded = payment._get_exceeded_breakdown()
            if exceeded and payment._is_breakdown_in_company_currency():
                # The form shows what the debts owe in their currency: without the amounts the error looks wrong.
                raise UserError(
                    _(
                        "In the breakdown of %(payment)s these debts receive more than they owe. "
                        "The company reconciles in %(currency)s, so they are compared in that currency:\n%(debts)s",
                        payment=label,
                        currency=payment.company_currency_id.name,
                        debts="\n".join(payment._get_exceeded_breakdown_detail(line) for line in exceeded),
                    )
                )
            if exceeded:
                raise UserError(
                    _(
                        "In the breakdown of %(payment)s these debts receive more than they owe: %(debts)s",
                        payment=label,
                        debts=", ".join(exceeded.move_id.mapped("display_name")),
                    )
                )

    def _get_exceeded_breakdown(self):
        """Return the lines of the breakdown that receive more than the debt owes."""
        self.ensure_one()
        currency = self.counterpart_currency_id
        company_currency = self.company_currency_id
        if not self._is_breakdown_in_company_currency():
            return self.breakdown_ids.filtered(
                lambda line: currency.compare_amounts(line.amount, line.amount_residual) > 0
            )
        # The total to break down is rounded to a cent of its currency, so up to that cent, converted, is rounding.
        tolerance = max(
            company_currency.round(currency.rounding * self.payment_total / self._get_amount_to_break_down()),
            company_currency.rounding,
        )
        return self.breakdown_ids.filtered(
            lambda line: company_currency.compare_amounts(
                self._get_breakdown_company_amount(line),
                abs(line.move_line_id.amount_residual) + tolerance,
            )
            > 0
        )

    def _is_breakdown_in_company_currency(self):
        """Whether the debts are reconciled in the company currency, although the amounts are typed in another one."""
        self.ensure_one()
        return self.counterpart_currency_id not in (self.destination_currency_id, self.company_currency_id)

    def _get_breakdown_company_amount(self, line):
        """What the debt receives, in the company currency and at the rate of the payment."""
        self.ensure_one()
        return self.company_currency_id.round(line.amount * self.payment_total / self._get_amount_to_break_down())

    def _get_exceeded_breakdown_detail(self, line):
        self.ensure_one()
        return _(
            "%(debt)s: owes %(owed)s and receives %(received)s",
            debt=line.move_id.display_name,
            owed=self.company_currency_id.format(abs(line.move_line_id.amount_residual)),
            received=self.company_currency_id.format(self._get_breakdown_company_amount(line)),
        )

    def _check_before_post(self):
        super()._check_before_post()
        self.filtered(lambda payment: payment.state == "draft")._check_breakdown()

    def action_post(self):
        to_post = self.filtered(lambda payment: payment.state == "draft")
        to_post._check_breakdown()
        # A payment back to draft keeps its entry: its breakdown may have changed since it was split.
        to_post.filtered(lambda payment: payment.move_id.state == "draft")._apply_breakdown_to_move()
        return super().action_post()

    # --- Journal entry ---

    def _generate_journal_entry(self, write_off_line_vals=None, force_balance=None, line_ids=None):
        res = super()._generate_journal_entry(
            write_off_line_vals=write_off_line_vals, force_balance=force_balance, line_ids=line_ids
        )
        # The core posts the entry right after creating it: split it before.
        self.filtered(lambda payment: payment._has_breakdown())._apply_breakdown_to_move()
        return res

    def _synchronize_to_moves(self, changed_fields):
        if not any(field_name in changed_fields for field_name in self._get_trigger_fields_to_synchronize()):
            return super()._synchronize_to_moves(changed_fields)
        # The core rewrites a single counterpart line: merge the parts before and split them again after.
        split = self.filtered(
            lambda payment: payment.move_id.state == "draft" and len(payment._seek_for_lines()[1]) > 1
        )
        split._merge_breakdown_counterparts()
        res = super()._synchronize_to_moves(changed_fields)
        split._apply_breakdown_to_move(raise_on_mismatch=False)
        return res

    def _merge_breakdown_counterparts(self):
        """Leave the counterpart of each draft entry as a single line, as the core builds it."""
        for payment in self.filtered(lambda payment: payment.move_id.state == "draft"):
            counterparts = payment._seek_for_lines()[1]
            if len(counterparts) < 2 and not counterparts.breakdown_debt_line_id:
                continue
            move = payment.move_id
            container = {"records": move}
            with move._check_balanced(container), move._sync_dynamic_lines(container):
                counterparts[0].write(
                    {
                        "balance": sum(counterparts.mapped("balance")),
                        "amount_currency": sum(counterparts.mapped("amount_currency")),
                        "breakdown_debt_line_id": False,
                    }
                )
                counterparts[1:].unlink()

    def _apply_breakdown_to_move(self, raise_on_mismatch=True):
        """Leave the counterpart of each draft entry as one line per debt of the breakdown.

        Idempotent: the parts are merged first, so the entry always follows the current breakdown.
        """
        self._merge_breakdown_counterparts()
        for payment in self.filtered(lambda payment: payment.move_id.state == "draft" and payment._has_breakdown()):
            counterpart = payment._seek_for_lines()[1]
            if len(counterpart) != 1:
                continue
            split = payment._get_breakdown_split(counterpart, raise_on_mismatch=raise_on_mismatch)
            if not split:
                continue
            currency = counterpart.currency_id
            total = abs(counterpart.amount_currency)
            sign = -1 if counterpart.amount_currency < 0 else 1
            company_currency = counterpart.company_currency_id
            balance_left = counterpart.balance
            parts = []
            for index, (debt, amount) in enumerate(split):
                amount_currency = sign * amount
                if index == len(split) - 1:
                    # The last part takes the rounding, so the parts add up to the original balance.
                    balance = balance_left
                elif currency == company_currency:
                    balance = amount_currency
                else:
                    balance = company_currency.round(counterpart.balance * amount / total)
                balance_left -= balance
                parts.append(
                    {
                        "amount_currency": amount_currency,
                        "balance": balance,
                        "breakdown_debt_line_id": debt.id,
                    }
                )
            move = payment.move_id
            container = {"records": move}
            with move._check_balanced(container), move._sync_dynamic_lines(container):
                # balance and amount_currency go together: create recomputes balance from a copied amount_currency.
                new_parts = [counterpart.copy_data(vals)[0] for vals in parts[1:]]
                counterpart.write(parts[0])
                self.env["account.move.line"].create(new_parts)

    def _has_breakdown(self):
        """Whether the counterpart of the entry is split between the debts."""
        self.ensure_one()
        return bool(self.breakdown_ids)

    def _get_breakdown_split(self, counterpart, raise_on_mismatch=True):
        """Return the (debt, amount) parts of the counterpart line, in its currency, or nothing to keep it whole."""
        self.ensure_one()
        if counterpart.currency_id.compare_amounts(
            sum(self.breakdown_ids.mapped("amount")), abs(counterpart.amount_currency)
        ):
            if raise_on_mismatch:
                raise UserError(
                    _(
                        "The breakdown of %(payment)s does not match its journal entry. Break down the amount again.",
                        payment=self._get_breakdown_label(),
                    )
                )
            return []
        return [(line.move_line_id, line.amount) for line in self.breakdown_ids]

    def _reconcile_after_post(self):
        # Each part with its own debt first: the core reconciliation then finds no counterpart left to spread.
        for payment in self.filtered(
            lambda payment: payment._has_breakdown()
            and payment.company_id.use_payment_pro
            and not payment.is_internal_transfer
        ):
            for part in payment.move_id.line_ids.filtered(
                lambda line: line.breakdown_debt_line_id and not line.reconciled and line.move_id.state == "posted"
            ):
                to_reconcile = part + part.breakdown_debt_line_id
                # The debt may be of a branch the user has no access to, as in account_payment_pro.
                if to_reconcile.company_id - self.env.companies:
                    to_reconcile = to_reconcile.sudo()
                to_reconcile.reconcile()
            # Selected credit notes are left out of the breakdown, so reconcile them with any remaining open debt.
            for account in payment.to_pay_move_line_ids.mapped("account_id"):
                remaining = payment.to_pay_move_line_ids.filtered(
                    lambda line, acc=account: not line.reconciled and line.account_id == acc
                )
                if remaining.filtered(lambda line: line.amount_residual > 0) and remaining.filtered(
                    lambda line: line.amount_residual < 0
                ):
                    if remaining.company_id - self.env.companies:
                        remaining = remaining.sudo()
                    remaining.reconcile()
        return super()._reconcile_after_post()

    def remove_all(self):
        self.action_remove_breakdown()
        return super().remove_all()

    def action_start_breakdown(self):
        self.ensure_one()
        if reason := self._get_breakdown_unavailable_reason():
            raise UserError(reason)
        self.use_breakdown = True

    def action_remove_breakdown(self):
        self.breakdown_ids.unlink()
        self.use_breakdown = False
        self.to_pay_move_line_ids.invalidate_recordset(["breakdown_amount"])

    # --- Column of the debts tab ---

    @api.model
    def _pop_breakdown_amounts(self, vals):
        """Take the amounts typed in the debts out of the commands, so the journal items are never written.

        Return the clean vals and the amount by journal item id."""
        amounts, commands = {}, []
        for command in vals.get("to_pay_move_line_ids") or []:
            if command[0] == Command.UPDATE and "breakdown_amount" in command[2]:
                line_vals = dict(command[2])
                amounts[command[1]] = line_vals.pop("breakdown_amount")
                if not line_vals:
                    continue
                command = Command.update(command[1], line_vals)
            commands.append(command)
        if amounts:
            vals = dict(vals, to_pay_move_line_ids=commands)
            if not commands:
                del vals["to_pay_move_line_ids"]
        return vals, amounts

    def _set_breakdown_amounts(self, amounts):
        """Save the typed amounts. A debt at zero has no line: without lines the payment behaves as always."""
        self.ensure_one()
        current = {line.move_line_id.id: line for line in self.breakdown_ids}
        to_create = []
        for debt_id, amount in amounts.items():
            line = current.get(debt_id, self.env["account.payment.breakdown"])
            if self.counterpart_currency_id.is_zero(amount or 0.0):
                line.unlink()
            elif line:
                line.amount = amount
            else:
                to_create.append({"payment_id": self.id, "move_line_id": debt_id, "amount": amount})
        self.env["account.payment.breakdown"].create(to_create)

    @api.model_create_multi
    def create(self, vals_list):
        popped = [self._pop_breakdown_amounts(vals) for vals in vals_list]
        payments = super().create([vals for vals, _amounts in popped])
        for payment, (_vals, amounts) in zip(payments, popped):
            if amounts:
                payment._set_breakdown_amounts(amounts)
        payments.to_pay_move_line_ids.invalidate_recordset(["breakdown_amount"])
        return payments

    def write(self, vals):
        vals, amounts = self._pop_breakdown_amounts(vals)
        res = super().write(vals)
        if amounts:
            for payment in self:
                payment._set_breakdown_amounts(amounts)
        if "counterpart_currency_id" in vals:
            self.to_pay_move_line_ids.invalidate_recordset(["breakdown_currency_id"])
        if amounts or "to_pay_move_line_ids" in vals:
            for payment in self.filtered("breakdown_ids"):
                # A debt that is no longer selected takes its amount with it.
                payment.breakdown_ids.filtered(
                    lambda line, debts=payment.to_pay_move_line_ids: line.move_line_id not in debts
                ).unlink()
            self.to_pay_move_line_ids.invalidate_recordset(["breakdown_amount"])
        return res

    # The debts are shared between payments: the context says whose amounts the column shows. The web client can't send
    # it, because it reads the payment without evaluating contexts that depend on the record.

    def web_read(self, specification):
        if len(self) == 1:
            self = self.with_context(breakdown_payment_id=self.id)
        return super(AccountPayment, self).web_read(specification)

    def onchange(self, values, field_names, fields_spec):
        self = self.with_context(breakdown_payment_id=self.id)
        if field_names == ["to_pay_move_line_ids"] and self._is_only_typing_breakdown(values):
            # The full onchange would take it as new debts: withholdings computed again and the amount moved.
            names = ("breakdown_total", "breakdown_difference", "breakdown_mismatch")
            # The form also sends back the previous result, which must not be taken as the new one.
            payment = self.new({name: value for name, value in values.items() if name not in names}, origin=self)
            return {"value": {name: payment[name] for name in names if name in fields_spec}}
        res = super(AccountPayment, self).onchange(values, field_names, fields_spec)
        self._add_breakdown_currency(res, values, fields_spec)
        return res

    def _add_breakdown_currency(self, res, values, fields_spec):
        """Refresh the currency of the column: the debts read it from the saved payment, so no change is detected."""
        value = res.get("value", {})
        currency_spec = fields_spec.get("to_pay_move_line_ids", {}).get("fields", {}).get("breakdown_currency_id")
        currency_id = values.get("counterpart_currency_id")
        if not self or currency_spec is None or not currency_id or "to_pay_move_line_ids" in value:
            return
        currency = self.env["res.currency"].browse(currency_id).web_read(currency_spec.get("fields") or {})[0]
        value["to_pay_move_line_ids"] = [
            Command.update(debt.id, {"breakdown_currency_id": currency}) for debt in self.to_pay_move_line_ids
        ]
        res["value"] = value

    def _is_only_typing_breakdown(self, values):
        """Whether the debts in the form are the same ones as in the last onchange."""
        debt_ids = set(self.to_pay_move_line_ids.ids)
        for command in values.get("to_pay_move_line_ids") or []:
            if command[0] in (Command.LINK, Command.UPDATE):
                debt_ids.add(command[1])
            elif command[0] in (Command.UNLINK, Command.DELETE):
                debt_ids.discard(command[1])
            elif command[0] in (Command.SET, Command.CLEAR):
                debt_ids = set(command[2] or [])
        previous = values.get("breakdown_debts_key", self.breakdown_debts_key if self else None)
        return bool(debt_ids) and previous == self._get_breakdown_debts_key(debt_ids)

    @api.onchange("to_pay_move_line_ids")
    def _onchange_to_pay_lines_adjust_amount(self):
        # With amounts typed, adding or removing a debt must not move the amount of the payment.
        return super(
            AccountPayment, self.filtered(lambda payment: not payment.breakdown_total)
        )._onchange_to_pay_lines_adjust_amount()

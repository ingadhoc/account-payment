from odoo import _, api, fields, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    # source string of the core message, to find it among the ones the core returns without reading a translation
    MISMATCH_CHECK_AMOUNT_MSG = (
        "The amount of the payment  does not match the amount of the selected check. "
        "Please try to deselect and select the check again."
    )

    withholding_line_ids = fields.One2many(
        compute="_compute_withholding_line_ids",
        store=True,
        readonly=False,
    )
    # amount is the gross amount (paid + withheld); the user works with the net one, as in 19.0
    withhold = fields.Selection(compute="_compute_withhold", store=True, readonly=False)
    withholding_net_amount = fields.Monetary(readonly=False, inverse="_inverse_withholding_net_amount")
    withholding_net_amount_signed = fields.Monetary(
        string="Net Amount in Currency",
        currency_field="currency_id",
        compute="_compute_withholding_net_amount_signed",
    )
    counterpart_currency_net_amount = fields.Monetary(
        string="Net Amount in Debt Currency",
        currency_field="counterpart_currency_id",
        compute="_compute_counterpart_currency_net_amount",
        inverse="_inverse_counterpart_currency_net_amount",
        readonly=False,
    )
    destination_currency_withholding_amount = fields.Monetary(
        string="Withholdings",
        currency_field="destination_currency_id",
        compute="_compute_destination_currency_withholding_amount",
        help="Withholdings in the debt currency, at the rate of the payment.",
    )
    # Round-trip of the onchange, to know how much the withholdings changed.
    previous_withholding_amount = fields.Monetary(
        currency_field="currency_id",
        store=True,
        copy=False,
    )

    ###################################################
    # the withholdings the selected debt carries
    ###################################################

    def _proposes_withholdings_from_debt(self):
        """Payments whose withholding lines come from the debt they pay: a draft payment pro payment whose debt
        carries withholdings, or one that already holds the lines of a debt that no longer does. A line typed by
        hand has no source tax, so it is never proposed nor removed from here."""
        self.ensure_one()
        if not (self.state == "draft" and self.use_payment_pro):
            return False
        return self._withholdings_come_from_debt() or bool(self._withholding_lines_from_debt())

    def _withholding_lines_from_debt(self):
        """The withholding lines proposed from an invoice: the ones carrying the amounts of its base line."""
        self.ensure_one()
        return self.withholding_line_ids.filtered("source_tax_id")

    def _withholdings_come_from_debt(self):
        """The selected debt carries withholdings of its own, so they are deducted from what it pays instead of
        being added on top of it, in a receipt as well."""
        self.ensure_one()
        return any(self.to_pay_move_line_ids.move_id.mapped("withholding_residual_amount_currency"))

    @api.depends("to_pay_move_line_ids", "partner_id", "company_id", "date")
    def _compute_withholding_line_ids(self):
        """The lines of the invoices being paid, the same ones "Register Payment" proposes: the core compares them
        with the ones already there, so changing the debt updates, adds and removes them."""
        for rec in self:
            if not rec._proposes_withholdings_from_debt():
                rec.withholding_line_ids = rec.withholding_line_ids
                continue
            base_lines = []
            for move in rec.to_pay_move_line_ids.move_id.filtered("withholding_residual_amount_currency"):
                move_base_lines, _dummy_tax_lines = move._get_rounded_base_and_tax_lines()
                base_lines += move_base_lines
            rec.withholding_line_ids = rec._withholding_lines_from_debt()._prepare_withholding_lines_commands(
                base_lines=base_lines,
                company=rec.company_id or self.env.company,
            )

    @api.depends("use_payment_pro", "withholding_amount", "amount")
    def _compute_withhold(self):
        """With payment pro the mode follows the withholding lines instead of being chosen by the user."""
        for rec in self:
            if not rec.use_payment_pro:
                rec.withhold = rec.withhold or "payment"
            elif not rec.withholding_line_ids:
                rec.withhold = "payment"
            elif rec.currency_id.is_zero(rec.amount - rec.withholding_amount):
                rec.withhold = "withhold"
            else:
                rec.withhold = "withhold_pay"

    ###################################################
    # el importe neto: lo que el usuario tipea y lee
    ###################################################

    @api.onchange("withholding_net_amount")
    def _onchange_withholding_net_amount(self):
        """The onchange lives apart from the inverse: the registry takes the last method of the MRO, so a module
        overriding the inverse would leave the field without an onchange."""
        self._inverse_withholding_net_amount()

    def _inverse_withholding_net_amount(self):
        for rec in self:
            amount = rec.withholding_net_amount + rec.withholding_amount
            if rec.currency_id and not rec.currency_id.is_zero(amount - rec.amount):
                rec.amount_exact = amount
                rec.amount = amount

    @api.depends("withholding_net_amount", "payment_type")
    def _compute_withholding_net_amount_signed(self):
        for rec in self:
            sign = -1 if rec.payment_type == "outbound" else 1
            rec.withholding_net_amount_signed = sign * rec.withholding_net_amount

    def _get_withholding_amount_in(self, currency, rate):
        """Withholdings in ``currency``, ``rate`` being its units per unit of the payment currency."""
        self.ensure_one()
        return self.withholding_amount * rate

    @api.depends(
        "counterpart_currency_amount",
        "withholding_amount",
        "counterpart_rate",
        "accounting_rate",
        "counterpart_currency_id",
    )
    def _compute_counterpart_currency_net_amount(self):
        for rec in self:
            withholding = rec._get_withholding_amount_in(rec.counterpart_currency_id, rec.counterpart_rate or 1.0)
            rec.counterpart_currency_net_amount = rec.counterpart_currency_amount - withholding

    @api.depends(
        "withholding_amount",
        "counterpart_rate",
        "accounting_rate",
        "counterpart_currency_id",
        "destination_currency_id",
    )
    def _compute_destination_currency_withholding_amount(self):
        # same A -> B2 conversion as _compute_payment_total
        for rec in self:
            if rec.counterpart_currency_id != rec.destination_currency_id:
                rate = 1.0 / rec.accounting_rate if rec.accounting_rate else 1.0
            else:
                rate = rec.counterpart_rate or 1.0
            rec.destination_currency_withholding_amount = rec._get_withholding_amount_in(
                rec.destination_currency_id, rate
            )

    @api.onchange("counterpart_currency_net_amount")
    def _onchange_counterpart_currency_net_amount(self):
        """The onchange lives apart from the inverse, for the same reason as the counterpart amount one."""
        self._inverse_counterpart_currency_net_amount()

    def _inverse_counterpart_currency_net_amount(self):
        for rec in self:
            withholding = rec._get_withholding_amount_in(rec.counterpart_currency_id, rec.counterpart_rate or 1.0)
            gross = rec.counterpart_currency_net_amount + withholding
            if rec.counterpart_currency_id and not rec.counterpart_currency_id.is_zero(
                gross - rec.counterpart_currency_amount
            ):
                rec.counterpart_currency_amount = gross
                rec._inverse_counterpart_currency_amount()

    @api.depends("withholding_line_ids.amount", "accounting_rate")
    def _compute_amount_company_currency_signed(self):
        """Without an entry the core converts the gross amount; what goes through the bank is the net one,
        which is also what the posted payment shows (its liquidity lines)."""
        super()._compute_amount_company_currency_signed()
        for rec in self.filtered(lambda x: not x.move_id and x.use_payment_pro and x.withholding_line_ids):
            if rec.accounting_rate and rec.currency_id != rec.company_currency_id:
                amount = rec.withholding_net_amount_signed / rec.accounting_rate
            else:
                amount = rec.currency_id._convert(
                    rec.withholding_net_amount_signed, rec.company_currency_id, rec.company_id, rec.date
                )
            rec.amount_company_currency_signed = rec.company_currency_id.round(amount)

    ###################################################
    # el importe del pago sigue a las retenciones
    ###################################################

    @api.depends("withholding_line_ids.amount")
    def _compute_amount(self):
        """Only to declare the dependency: what the withholdings move lives in _adjust_computed_amount, which
        payment pro calls before syncing amount_exact."""
        super()._compute_amount()

    def _adjust_computed_amount(self):
        """EXTENDS account_payment_pro: with withholdings the amount of a check payment is not the one the core
        computes."""
        super()._adjust_computed_amount()
        # the checks are the net amount: the gross one adds the withholdings
        for rec in self.filtered(
            lambda x: x.state == "draft"
            and x._is_latam_check_payment()
            and x._get_latam_checks()
            and x.withholding_line_ids
        ):
            # the lines, and not the withholding_amount they add up to: this compute declares them as its
            # dependency, so the total may still be the old one while they are being recomputed
            rec.amount = rec.l10n_latam_checks_amount + sum(rec.withholding_line_ids.mapped("amount"))
        # without checks the core assigns nothing, and an unassigned new record falls back to 0: keep the amount
        for rec in self.filtered(
            lambda x: x.state == "draft" and x._is_latam_check_payment() and not x._get_latam_checks()
        ):
            rec.amount = rec.amount_exact
        # out of the draft state the amount is the one the payment was confirmed with: action_post numbers the
        # withholdings, and that write on the one2many fires this compute again, where the checks leave the
        # amount at the net one
        for rec in self.filtered(
            lambda x: x.state != "draft" and x._is_latam_check_payment() and x.withholding_line_ids and x.amount_exact
        ):
            rec.amount = rec.amount_exact

    @api.onchange("withholding_amount")
    def _onchange_withholding_amount(self):
        """Single onchange of the field: the previous total is booked once and each payment takes its branch, so
        the result does not depend on the order the methods are defined in."""
        for rec in self:
            delta = rec.withholding_amount - rec.previous_withholding_amount
            rec.previous_withholding_amount = rec.withholding_amount
            if rec.partner_type == "supplier" or rec._withholdings_come_from_debt():
                rec._follow_selected_debt()
            else:
                rec._keep_typed_net_amount(delta)

    def _follow_selected_debt(self):
        """When the withholdings change (the selected debt, its base, or the partner changed), the gross amount
        follows the selected debt, up and down and never below zero. Supplier payments, and receipts whose
        withholdings come from the debt; not with third party checks already selected, where the checks set the
        amount."""
        third_party_checks = (
            "in_third_party_checks",
            "out_third_party_checks",
            "return_third_party_checks",
            "new_third_party_checks",
        )
        for rec in self.filtered(
            lambda x: x.use_payment_pro
            and x.state == "draft"
            and (x.partner_type == "supplier" or x._withholdings_come_from_debt())
            and x.currency_id
            and (x.payment_method_code not in third_party_checks or not x._get_latam_checks())
        ):
            amount = max(rec.amount + rec._get_payment_difference_in_currency_a(), 0.0)
            if not rec.currency_id.is_zero(amount - rec.amount):
                rec.amount = amount
                rec.amount_exact = amount

    def _keep_typed_net_amount(self, delta):
        """Outside a supplier payment the net the user typed stays put: the gross follows the withholdings and
        the difference shows up as the adjustment to make, as in 19.0, where the amount was the net one and
        ``_onchange_withholdings`` of l10n_ar_tax only moved it on supplier payments."""
        self.ensure_one()
        if not self.use_payment_pro or self.state != "draft":
            return
        if not self.currency_id or self.currency_id.is_zero(delta):
            return
        amount = max(self.amount + delta, 0.0)
        self.amount = amount
        self.amount_exact = amount

    @api.onchange("partner_id")
    def _onchange_partner_id_follow_debt(self):
        """A new partner brings its own debt: the amount follows it, as when the withholdings change."""
        self.filtered(lambda x: x.partner_id != x._origin.partner_id)._follow_selected_debt()

    def _on_currency_changed(self, old_currency):
        """EXTENDS account_payment_pro: the withholding lines are in the payment currency as well, and they follow
        the rate of the payment (the one the entry books, which the user can type) and not the one of the day."""
        super()._on_currency_changed(old_currency)
        for rec in self:
            old_rate = rec._get_accounting_rate_for(old_currency)
            new_rate = rec.accounting_rate
            if not old_rate or not new_rate:
                continue
            for line in rec.withholding_line_ids:
                line.update(
                    {
                        "base_amount": rec.currency_id.round(line.base_amount / old_rate * new_rate),
                        "amount": rec.currency_id.round(line.amount / old_rate * new_rate),
                    }
                )

    def _books_no_liquidity_line(self):
        """EXTENDS account_payment_pro: a withholding-only payment has no liquidity line."""
        return self.withhold == "withhold" or super()._books_no_liquidity_line()

    def action_amount_from_checks(self):
        """EXTENDS account_payment_pro: the checks are the net amount, so the gross one adds the withholdings."""
        super().action_amount_from_checks()
        for rec in self.filtered(lambda x: x.state == "draft" and x._is_latam_check_payment()):
            rec.amount += rec.withholding_amount

    def _get_blocking_l10n_latam_warning_msg(self):
        """The core compares the checks with the payment amount, but with withholdings they pay the net one."""
        mismatch_msg = _(
            "The amount of the payment  does not match the amount of the selected check. "
            "Please try to deselect and select the check again."
        )
        msgs = super()._get_blocking_l10n_latam_warning_msg()
        with_withholdings = self.filtered(
            lambda x: x.state == "draft" and x._is_latam_check_payment() and x.withholding_line_ids
        )
        if not with_withholdings:
            return msgs
        # the core message is dropped by its position, never by its text: each module translates the same source
        # string with its own catalog, so comparing the translated ones only matches in English. Both calls run
        # over the same records and build the list the same way, so the two are aligned.
        source_msgs = super(AccountPayment, self.with_context(lang="en_US"))._get_blocking_l10n_latam_warning_msg()
        msgs = [msg for msg, source in zip(msgs, source_msgs) if source != self.MISMATCH_CHECK_AMOUNT_MSG]
        for rec in self.filtered(lambda x: x.state == "draft" and x._is_latam_check_payment()):
            checks_amount = sum(rec._get_latam_checks().mapped("amount"))
            if not rec.currency_id.is_zero(checks_amount - rec.withholding_net_amount):
                msgs.append(mismatch_msg)
        return msgs

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_previous_withholding_amount()
        return records

    def write(self, vals):
        res = super().write(vals)
        if "withholding_line_ids" in vals and "previous_withholding_amount" not in vals:
            self._sync_previous_withholding_amount()
        return res

    def _sync_previous_withholding_amount(self):
        """The onchange reads it to know how much the withholdings moved, so a saved record carries the real total
        even when it was not created through the form."""
        for rec in self:
            if rec.currency_id and not rec.currency_id.is_zero(
                rec.withholding_amount - rec.previous_withholding_amount
            ):
                rec.previous_withholding_amount = rec.withholding_amount

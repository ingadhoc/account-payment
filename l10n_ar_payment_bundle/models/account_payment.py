from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Command


class AccountPayment(models.Model):
    _inherit = "account.payment"

    is_main_payment = fields.Boolean(compute="_compute_is_main_payment", store=True)
    main_payment_id = fields.Many2one("account.payment")
    link_payment_ids = fields.One2many(comodel_name="account.payment", inverse_name="main_payment_id")
    to_pay_move_line_ids = fields.Many2many(recursive=True)
    counterpart_exchange_rate = fields.Float(recursive=True)
    bundle_counterpart_currency_amount = fields.Monetary(
        currency_field="counterpart_currency_id",
        compute="_compute_bundle_counterpart_currency_amount",
    )
    partner_id = fields.Many2one(recursive=True)

    show_move_button = fields.Boolean(compute="_compute_show_move_button")
    warnings = fields.Json(
        compute="_compute_warnings",
    )

    @api.depends("link_payment_ids.move_id")
    def _compute_show_move_button(self):
        for rec in self:
            rec.show_move_button = bool(rec.link_payment_ids.mapped("move_id"))

    @api.depends("payment_method_line_id")
    def _compute_is_main_payment(self):
        for rec in self:
            rec.is_main_payment = rec.payment_method_line_id.payment_method_id.code == "payment_bundle"

    @api.onchange("is_main_payment")
    def _onchange_is_main_payment(self):
        self.filtered("is_main_payment").amount = 0

    @api.onchange("company_id")
    def _onchange_company_id(self):
        if self.link_payment_ids:
            self.link_payment_ids = [Command.clear()]

    @api.depends("link_payment_ids")
    def _compute_payment_total(self):
        super()._compute_payment_total()
        for rec in self:
            rec.payment_total += sum(rec.link_payment_ids.mapped("payment_total"))

    @api.depends("counterpart_currency_amount", "link_payment_ids.counterpart_currency_amount")
    def _compute_bundle_counterpart_currency_amount(self):
        """
        We added this computed field because we cannot modify counterpart_currency_amount,
        since as it is used into the journal entry.
        """
        main_payment_ids = self.filtered("is_main_payment")
        (self - main_payment_ids).bundle_counterpart_currency_amount = False
        for rec in main_payment_ids:
            rec.bundle_counterpart_currency_amount = float(rec.counterpart_currency_amount) + float(
                sum(rec.link_payment_ids.mapped("counterpart_currency_amount"))
            )

    @api.depends()
    def _compute_counterpart_currency_amount(self):
        main_payment_ids = self.filtered("is_main_payment")
        super(AccountPayment, self - main_payment_ids)._compute_counterpart_currency_amount()
        for rec in main_payment_ids:
            if rec.counterpart_currency_id and rec.counterpart_exchange_rate:
                rec.counterpart_currency_amount = (
                    rec.withholdings_amount + rec.write_off_amount
                ) / rec.counterpart_exchange_rate
            else:
                rec.counterpart_currency_amount = False

    @api.depends("use_payment_pro", "main_payment_id")
    def _compute_available_journal_ids(self):
        super()._compute_available_journal_ids()
        for rec in self:
            if not rec.company_id:
                continue

            bundle_journal_id = rec.company_id._get_bundle_journal(rec.payment_type)
            journals = rec.available_journal_ids

            # If it's a linked payment remove bundle journal and journals with currency
            if rec.main_payment_id:
                journals = journals.filtered(lambda j: j._origin.id != bundle_journal_id and not j.currency_id)
            # If company doesn't use Payment Pro just remove bundle journal
            elif not rec.use_payment_pro:
                journals = journals.filtered(lambda j: j._origin.id != bundle_journal_id)

            rec.available_journal_ids = journals

    @api.depends("main_payment_id.to_pay_move_line_ids")
    def _compute_to_pay_move_lines(self):
        with_main_payments = self.filtered("main_payment_id")
        for rec in with_main_payments:
            rec.to_pay_move_line_ids = rec.main_payment_id.to_pay_move_line_ids
        super(AccountPayment, self - with_main_payments)._compute_to_pay_move_lines()

    @api.depends("main_payment_id")
    def _compute_l10n_ar_withholding_line_ids(self):
        with_main_payments = self.filtered("main_payment_id")
        for rec in with_main_payments:
            rec.l10n_ar_withholding_line_ids = False
        super(AccountPayment, self - with_main_payments)._compute_l10n_ar_withholding_line_ids()

    # @api.depends("main_payment_id.counterpart_exchange_rate")
    # def _compute_counterpart_exchange_rate(self):
    #     with_main_payments = self.filtered(lambda x: x.main_payment_id and not x.counterpart_exchange_rate)
    #     for rec in with_main_payments:
    #         rec.counterpart_exchange_rate = rec.main_payment_id.counterpart_exchange_rate
    #     super(AccountPayment, self - with_main_payments)._compute_counterpart_exchange_rate()

    @api.constrains("amount", "is_main_payment")
    def _check_amount_in_main_payment(self):
        if self.filtered(lambda x: x.is_main_payment and x.amount != 0):
            raise ValidationError(_("The payment bundle amount always must be Zero"))

    @api.constrains("company_id", "main_payment_id", "link_payment_ids")
    def _check_bundle_company_consistency(self):
        for rec in self:
            if rec.main_payment_id and rec.company_id != rec.main_payment_id.company_id:
                raise ValidationError(_("The main payment and linked payment must belong to the same company."))

            if rec.link_payment_ids.filtered(lambda p: p.company_id != rec.company_id):
                raise ValidationError(_("The main payment and linked payments must belong to the same company."))

    @api.onchange("withholdings_amount")
    def _onchange_withholdings(self):
        main_payments = self.filtered("is_main_payment")
        main_payments.amount = 0
        for rec in self.filtered(lambda x: x.main_payment_id):
            amount = rec.amount + rec.payment_difference
            rec.amount = amount if amount > 0 else 0
        super(AccountPayment, self - main_payments)._onchange_withholdings()

    @api.onchange("counterpart_currency_id")
    def _onchange_counterpart_currency_id(self):
        self.mapped("link_payment_ids").counterpart_currency_id = self.counterpart_currency_id

    def _get_payment_bundles(self):
        main_payments = self.filtered("is_main_payment")
        bundles = super(AccountPayment, self - main_payments)._get_payment_bundles()
        for rec in main_payments:
            bundles[rec.id] += rec + rec.link_payment_ids
        return bundles

    def _select_bundle(self, bundles):
        self.ensure_one()
        if self.is_main_payment:
            return bundles.get(self.id)
        return super()._select_bundle(bundles)

    def action_post(self):
        for rec in self:
            if rec.link_payment_ids and rec.payment_method_code != "payment_bundle":
                rec.link_payment_ids.unlink()

            if rec.main_payment_id and not rec.main_payment_id.name:
                raise ValidationError(_("The main payment must have a name before a linked payment can be posted."))

        # A payment turned into a main bundle payment after being posted keeps its old entry: drop it,
        # since _bypass_journal_entry only prevents creating a new one.
        self._bypass_journal_entry().move_id.filtered(lambda m: m.state == "draft").with_context(
            force_delete=True
        ).unlink()

        res = super(AccountPayment, self).action_post()

        for rec in self:
            start_number = len(rec.link_payment_ids.filtered(lambda x: x.name is not False))
            for i, payment in enumerate(rec.link_payment_ids, start=start_number):
                if not payment.name:
                    payment.name = f"{rec.name} ({i + 1})"

        draft_linked = self.filtered(lambda x: x.state != "draft").link_payment_ids.filtered(
            lambda x: x.state == "draft"
        )
        if draft_linked:
            draft_linked.action_post()

        # Envío diferido del recibo del main: acá los vinculados ya imputaron, así el
        # PDF sale con los comprobantes y no "A cuenta" (receiptbook lo saltea en el post).
        self.filtered("is_main_payment")._send_receiptbook_mail()

        return res

    def _send_receiptbook_mail(self):
        # Linked payments are listed on the main payment receipt, which is the only one sent.
        return super(AccountPayment, self.filtered(lambda x: not x.main_payment_id))._send_receiptbook_mail()

    def _reconcile_after_post(self):
        """Conciliamos las contrapartidas del bundle entre sí, además de contra la deuda.

        El super concilia pago por pago: la contrapartida de cada pago contra las
        to_pay_move_line_ids que todavía estén sin conciliar. Cuando una línea del bundle va
        en sentido opuesto al resto (típico: el ajuste por redondeo, o un cheque rechazado que
        se paga en el momento con efectivo), el primer pago cubre toda la deuda y queda con
        residuo, y esa línea de sentido opuesto ya no encuentra deuda libre: sólo podía
        compensarse contra el residuo del hermano, que no está en to_pay_move_line_ids. Queda
        entonces una conciliación parcial con dos apuntes abiertos que netean cero.
        """
        res = super()._reconcile_after_post()
        valid_account_types = self._get_valid_payment_account_types()
        bundles = (self.mapped("main_payment_id") | self.filtered("is_main_payment")).filtered(
            lambda x: x.company_id.use_payment_pro and not x.is_internal_transfer
        )
        for main in bundles:
            amls = (main | main.link_payment_ids).move_id.line_ids.filtered(
                lambda x: (
                    not x.reconciled
                    and x.move_id.state == "posted"
                    and x.account_id.account_type in valid_account_types
                )
            )
            for account in amls.account_id:
                for partner in amls.partner_id:
                    lines = amls.filtered(lambda x: x.account_id == account and x.partner_id == partner)
                    residuals = lines.mapped("amount_residual")
                    if any(residual > 0 for residual in residuals) and any(residual < 0 for residual in residuals):
                        lines.reconcile()
        return res

    def action_draft(self):
        active_links = self.link_payment_ids.filtered(lambda p: p.state != "canceled")
        res = super(AccountPayment, self + active_links).action_draft()
        if self.main_payment_id:
            return {
                "type": "ir.actions.act_window",
                "res_model": "account.payment",
                "view_mode": "form",
                "res_id": self.id,
                "context": self.env.context,
            }
        return res

    def action_cancel(self):
        res = super(AccountPayment, self + self.link_payment_ids).action_cancel()
        return res

    def _bypass_journal_entry(self):
        # Only main bundle payments (is_main_payment, no main_payment_id) without write-off or withholdings skip journal entry.
        # Linked payments and regular payments always create journal entries, including write-off.
        return self.filtered(
            lambda x: x.is_main_payment and not x.main_payment_id and not (x.write_off_amount or x.withholdings_amount)
        )

    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        res = super()._prepare_move_lines_per_type(write_off_line_vals=write_off_line_vals, force_balance=force_balance)
        # The main payment amount is always zero: its liquidity line would be a zero line on the bundle journal
        # account. l10n_ar_tax already drops it when there are withholdings; do the same for write-off only.
        liquidity_lines = res.get("liquidity_lines", [])
        if (
            self.is_main_payment
            and liquidity_lines
            and all(self.company_currency_id.is_zero(line["balance"]) for line in liquidity_lines)
        ):
            res["liquidity_lines"] = []
        return res

    def _seek_for_lines(self):
        liquidity_lines, counterpart_lines, writeoff_lines = super()._seek_for_lines()
        # Without a liquidity line, core promotes a single write-off line to liquidity. A main payment has
        # none on purpose, so keep that line as write-off (otherwise amount_company_currency_signed takes it).
        if self.is_main_payment:
            promoted = liquidity_lines.filtered(lambda x: x.account_id not in self._get_valid_liquidity_accounts())
            liquidity_lines -= promoted
            writeoff_lines |= promoted
        return liquidity_lines, counterpart_lines, writeoff_lines

    def _generate_journal_entry(self, write_off_line_vals=None, force_balance=None, line_ids=None):
        super(AccountPayment, self - self._bypass_journal_entry())._generate_journal_entry(
            write_off_line_vals=write_off_line_vals,
            force_balance=force_balance,
            line_ids=line_ids,
        )

    @api.depends("partner_id", "amount", "date", "payment_type")
    def _compute_duplicate_payment_ids(self):
        # Delete this when https://github.com/odoo/odoo/pull/210164 is merged
        # Bypass the duplicate payment check for main payments
        for rec in self:
            if rec.main_payment_id:
                rec.duplicate_payment_ids = False
            else:
                super()._compute_duplicate_payment_ids()

    def button_open_invoices(self):
        """Redirect the user to the invoice(s) paid by this payment.
        :return: An action on account.move.
        """
        self.ensure_one()
        if self.is_main_payment:
            return (
                (
                    self.invoice_ids
                    | self.reconciled_invoice_ids
                    | self.link_payment_ids.mapped("invoice_ids")
                    | self.link_payment_ids.mapped("reconciled_invoice_ids")
                )
                .with_context(create=False)
                ._get_records_action(
                    name=_("Paid Invoices"),
                )
            )
        return super().button_open_invoices()

    def button_open_bills(self):
        """Redirect the user to the bill(s) paid by this payment.
        :return:    An action on account.move.
        """
        self.ensure_one()
        if self.is_main_payment:
            action = {
                "name": _("Paid Bills"),
                "type": "ir.actions.act_window",
                "res_model": "account.move",
                "context": {"create": False},
            }
            reconciled_bill_ids = self.reconciled_bill_ids | self.link_payment_ids.mapped("reconciled_bill_ids")
            if len(reconciled_bill_ids) == 1:
                action.update(
                    {
                        "view_mode": "form",
                        "res_id": reconciled_bill_ids.id,
                    }
                )
            else:
                action.update(
                    {
                        "view_mode": "list,form",
                        "domain": [("id", "in", reconciled_bill_ids.ids)],
                    }
                )
            return action
        return super().button_open_bills()

    @api.depends()
    def _compute_stat_buttons_from_reconciliation(self):
        for rec in self:
            super()._compute_stat_buttons_from_reconciliation()
            if rec.is_main_payment:
                linked_payments = rec.link_payment_ids
                reconciled_invoice_ids = rec.reconciled_invoice_ids | linked_payments.mapped("reconciled_invoice_ids")
                reconciled_bill_ids = rec.reconciled_bill_ids | linked_payments.mapped("reconciled_bill_ids")
                rec.reconciled_invoices_count = len(reconciled_invoice_ids)
                rec.reconciled_bills_count = len(reconciled_bill_ids)

    def button_open_journal_entry(self):
        """Redirect the user to this payment journal.
        :return:    An action on account.move.
        """
        self.ensure_one()
        if self.is_main_payment:
            move_ids = self.move_id | self.link_payment_ids.mapped("move_id")
            return move_ids._get_records_action(
                name=_("Journal Entry"),
            )
        return super().button_open_journal_entry()

    @api.depends()
    def _compute_matched_amounts(self):
        super()._compute_matched_amounts()
        if self.filtered(lambda x: x.payment_method_line_id.payment_method_id.code == "payment_bundle"):
            for rec in self.filtered("is_main_payment"):
                linked_payments = rec.link_payment_ids
                rec.matched_amount += sum(linked_payments.mapped("matched_amount"))
                rec.unmatched_amount = abs(rec.payment_total) - rec.matched_amount

            for rec in self - self.filtered("is_main_payment"):
                rec.unmatched_amount = 0.0

    @api.depends("move_id.line_ids")
    def _compute_matched_move_line_ids(self):
        super()._compute_matched_move_line_ids()
        for rec in self.filtered("is_main_payment"):
            rec.matched_move_line_ids |= rec.link_payment_ids.mapped("matched_move_line_ids")

    def _get_mached_payment(self):
        return super()._get_mached_payment() + self.link_payment_ids.ids

    @api.depends("main_payment_id.partner_id")
    def _compute_partner_id(self):
        super()._compute_partner_id()
        for rec in self.filtered("main_payment_id"):
            rec.partner_id = rec.main_payment_id.partner_id

    def write(self, vals):
        res = super().write(vals)
        # Linked payments get partner_id from a compute, not from write(), so core never syncs their entries
        if "partner_id" in vals:
            # One by one: the patched core _synchronize_to_moves reads self.outstanding_account_id inside its loop
            for linked in self.link_payment_ids.filtered("move_id"):
                linked._synchronize_to_moves({"partner_id"})
        return res

    def _compute_payment_difference(self):
        for rec in self.filtered("main_payment_id"):
            payments = rec.main_payment_id.link_payment_ids
            amount_outbound = sum(
                payments.filtered(lambda p: p.payment_type == "outbound").mapped("amount_company_currency_signed")
            )
            amount_inbound = sum(
                payments.filtered(lambda p: p.payment_type == "inbound").mapped("amount_company_currency_signed")
            )
            amount_payments = abs(amount_inbound + amount_outbound)

            rec.payment_difference = (
                abs(rec.main_payment_id.to_pay_amount)
                - amount_payments
                - rec.main_payment_id.withholdings_amount
                - rec.main_payment_id.write_off_amount
            )

        for rec in self - self.filtered("main_payment_id"):
            return super()._compute_payment_difference()

    @api.depends("payment_type", "link_payment_ids.payment_type")
    def _compute_warnings(self):
        for rec in self:
            warnings = {}
            if rec.state == "draft" and rec.is_main_payment and rec.link_payment_ids:
                linked_types = rec.link_payment_ids.mapped("payment_type")
                if len(set(linked_types)) > 1 or rec.payment_type not in linked_types:
                    warnings["payment_type_warning"] = {
                        "level": "info",
                        "message": _(
                            "The payment type of the main payment differs from one or more linked payments. Note that the main payment type only impacts withholdings and write-offs."
                        ),
                    }

            rec.warnings = warnings

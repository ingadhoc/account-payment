import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Command, Domain


class AccountPayment(models.Model):
    _inherit = "account.payment"

    is_main_payment = fields.Boolean(compute="_compute_is_main_payment", store=True)
    main_payment_id = fields.Many2one("account.payment")
    link_payment_ids = fields.One2many(comodel_name="account.payment", inverse_name="main_payment_id")
    to_pay_move_line_ids = fields.Many2many(recursive=True)
    link_payments_total = fields.Monetary(
        currency_field="destination_currency_id",
        compute="_compute_link_payments_total",
    )
    # payment_total firmado según la dirección del pago principal: las líneas opuestas
    # (devoluciones/vueltos) se muestran en negativo para que la columna de la solapa
    # "Pagos" (y su total) netee, igual que el total del bundle (ticket 121656).
    payment_total_signed = fields.Monetary(
        currency_field="destination_currency_id",
        compute="_compute_payment_total_signed",
        string="Payment Total (signed)",
    )
    partner_id = fields.Many2one(recursive=True)
    state = fields.Selection(recursive=True)
    is_reconciled = fields.Boolean(recursive=True)

    show_move_button = fields.Boolean(compute="_compute_show_move_button")
    warnings = fields.Json(
        compute="_compute_warnings",
    )
    payment_total = fields.Monetary(recursive=True)
    counterpart_currency_id = fields.Many2one(recursive=True)

    @api.constrains("amount", "amount_exact", "is_main_payment")
    def _check_amount_in_main_payment(self):
        if self.filtered(
            lambda x: x.is_main_payment
            and (x.amount != 0 or (x.currency_id and not x.currency_id.is_zero(x.amount_exact)))
        ):
            raise ValidationError(_("The payment bundle amount always must be Zero"))

    @api.constrains("company_id", "main_payment_id", "link_payment_ids")
    def _check_bundle_company_consistency(self):
        for rec in self:
            if rec.main_payment_id and rec.company_id != rec.main_payment_id.company_id:
                raise ValidationError(_("The main payment and linked payment must belong to the same company."))

            if rec.link_payment_ids.filtered(lambda p: p.company_id != rec.company_id):
                raise ValidationError(_("The main payment and linked payments must belong to the same company."))

    def _check_bundle_currency_consistency(self):
        for rec in self.filtered("main_payment_id"):
            if rec.counterpart_currency_id != rec.main_payment_id.counterpart_currency_id:
                raise ValidationError(
                    _(
                        "The counterpart currency of a linked payment must match "
                        "the main payment's counterpart currency."
                    )
                )

    @api.depends("link_payment_ids.move_id")
    def _compute_show_move_button(self):
        for rec in self:
            rec.show_move_button = bool(rec.link_payment_ids.mapped("move_id"))

    @api.depends("payment_method_line_id")
    def _compute_is_main_payment(self):
        for rec in self:
            rec.is_main_payment = rec.payment_method_line_id.payment_method_id.code == "payment_bundle"

    @api.depends("link_payment_ids.state")
    def _compute_state(self):
        super()._compute_state()
        # Without a liquidity line the core would turn the main payment Reconciled on its own, so it follows
        # its linked payments instead: Reconciled only when all the active ones are. With no linked payments at
        # all there is no statement to wait for: it is Reconciled as soon as it has its own entry.
        for rec in self.filtered(lambda x: x.is_main_payment and x.state in ("paid", "reconciled")):
            active_links = rec.link_payment_ids.filtered(lambda p: p.state != "canceled")
            if active_links:
                done = all(p.state == "reconciled" for p in active_links)
            else:
                done = bool(rec.move_id) and not rec.link_payment_ids
            rec.state = "reconciled" if done else "paid"

    def _is_own_debt_applied(self):
        """Whether the debt lines of the main payment's own entry (withholdings, write-off) are settled.

        The core cannot tell it: it always reads a zero-amount payment as reconciled.
        """
        self.ensure_one()
        if not self.move_id:
            return True
        __, counterpart_lines, write_off_lines = self._seek_for_lines()
        lines = (counterpart_lines + write_off_lines).filtered(lambda line: line.account_id.reconcile)
        residual = "amount_residual" if self.currency_id == self.company_id.currency_id else "amount_residual_currency"
        return self.currency_id.is_zero(sum(lines.mapped(residual)))

    @api.depends(
        "link_payment_ids.is_reconciled",
        "link_payment_ids.state",
        "move_id.line_ids.amount_residual",
        "move_id.line_ids.amount_residual_currency",
    )
    def _compute_reconciliation_status(self):
        super()._compute_reconciliation_status()
        # The main payment is applied when its own lines and the ones of all its active linked payments are
        for rec in self.filtered("is_main_payment"):
            active_links = rec.link_payment_ids.filtered(lambda p: p.state != "canceled")
            rec.is_reconciled = (
                bool(rec.move_id or active_links)
                and rec._is_own_debt_applied()
                and all(active_links.mapped("is_reconciled"))
            )

    @api.onchange("company_id", "partner_id")
    def _onchange_company_id(self):
        """si cambia partner o company por ahora limpiamos los pagos, eventualmente podríamos hacer partner_id computado
        y que, si cambia, se actualice. pero en tal caso habría que revisar otros campos que deberían recomputarse (cuentas, tokens, etc).
        """
        if self.link_payment_ids:
            self.link_payment_ids = [Command.clear()]

    @api.depends("payment_total", "payment_type", "main_payment_id.payment_type")
    def _compute_payment_total_signed(self):
        """payment_total firmado según la dirección del pago principal.

        payment_total es una magnitud sin signo (en B2/destination_currency_id). Firmamos
        las líneas linkeadas: las que van en la dirección del principal suman y las opuestas
        (devoluciones/vueltos) restan. Es la única fuente de signo del bundle — todas las
        agregaciones netean sumando este campo. En v18 el neteo salía "gratis" porque
        payment_total era firmado; en v19 pasó a ser magnitud y se perdió, haciendo que una
        devolución sumara en vez de restar (regresión, ticket 121656). No reusamos
        amount_company_currency_signed para no romper multimoneda.
        """
        for rec in self:
            if rec.main_payment_id and rec.payment_type != rec.main_payment_id.payment_type:
                rec.payment_total_signed = -rec.payment_total
            else:
                rec.payment_total_signed = rec.payment_total

    @api.depends("link_payment_ids.payment_total_signed", "is_main_payment", "destination_currency_withholding_amount")
    def _compute_payment_total(self):
        super()._compute_payment_total()
        for rec in self:
            rec.payment_total += sum(rec.link_payment_ids.mapped("payment_total_signed"))
            # the main payment amount is zero, so its withholdings are not in the gross amount
            if rec.is_main_payment:
                rec.payment_total += rec.destination_currency_withholding_amount

    @api.depends("main_payment_id.payment_difference")
    def _compute_to_pay_amount(self):
        for rec in self.filtered("main_payment_id"):
            rec.to_pay_amount = rec.main_payment_id.payment_difference
        super(AccountPayment, self - self.filtered("main_payment_id"))._compute_to_pay_amount()

    @api.depends("link_payment_ids.payment_total_signed")
    def _compute_link_payments_total(self):
        """
        We added this computed field because we cannot modify counterpart_currency_amount,
        since as it is used into the journal entry.
        """
        main_payment_ids = self.filtered("is_main_payment")
        (self - main_payment_ids).link_payments_total = False
        for rec in main_payment_ids:
            rec.link_payments_total = sum(rec.link_payment_ids.mapped("payment_total_signed"))

    @api.depends("use_payment_pro", "main_payment_id", "is_internal_transfer")
    def _compute_available_journal_ids(self):
        super()._compute_available_journal_ids()
        for rec in self:
            if not rec.company_id:
                continue

            bundle_journal_id = rec.company_id._get_bundle_journal(rec.payment_type)
            bundle_journals = rec.available_journal_ids.filtered(lambda j: j._is_bundle_journal())
            # A linked payment can use any journal but the bundle ones (any currency allowed)
            if not (rec.main_payment_id or rec.is_internal_transfer or not rec.use_payment_pro):
                bundle_company = self.env["account.journal"].browse(bundle_journal_id).sudo().company_id
                bundle_journals = bundle_journals.filtered(lambda j: j.sudo().company_id != bundle_company)

            rec.available_journal_ids -= bundle_journals

    def _compute_destination_journal_domain(self):
        super()._compute_destination_journal_domain()

        for rec in self.filtered(lambda p: p.is_internal_transfer and p.destination_company_id):
            bundle_journal_id = rec.company_id._get_bundle_journal(rec.payment_type)
            if not bundle_journal_id:
                continue

            rec.destination_journal_domain = Domain(rec.destination_journal_domain or []) & Domain(
                [("id", "!=", bundle_journal_id)]
            )

    @api.depends("main_payment_id.to_pay_move_line_ids")
    def _compute_to_pay_move_lines(self):
        with_main_payments = self.filtered("main_payment_id")
        for rec in with_main_payments:
            rec.to_pay_move_line_ids = rec.main_payment_id.to_pay_move_line_ids
        super(AccountPayment, self - with_main_payments)._compute_to_pay_move_lines()

    @api.onchange("counterpart_currency_id")
    def _onchange_counterpart_currency_id_filter_lines(self):
        # Linked payments take debt and currency from the main payment: re-adding all debt would ignore its selection.
        super(AccountPayment, self - self.filtered("main_payment_id"))._onchange_counterpart_currency_id_filter_lines()

    @api.depends("main_payment_id")
    def _compute_withholding_line_ids(self):
        with_main_payments = self.filtered("main_payment_id")
        for rec in with_main_payments:
            rec.withholding_line_ids = False
        super(AccountPayment, self - with_main_payments)._compute_withholding_line_ids()

    @api.depends("is_main_payment", "withholding_amount")
    def _compute_amount(self):
        main_paments = self.filtered("is_main_payment")
        main_paments.amount = 0.0
        main_paments.amount_exact = 0.0
        super(AccountPayment, self - main_paments)._compute_amount()

    def _keep_typed_net_amount(self, delta):
        # the main payment moves no money: its withholdings are not added to an amount that must stay zero
        self.ensure_one()
        if not self.is_main_payment:
            super()._keep_typed_net_amount(delta)

    def _inverse_withholding_net_amount(self):
        super(AccountPayment, self - self.filtered("is_main_payment"))._inverse_withholding_net_amount()

    @api.onchange("to_pay_move_line_ids", "is_main_payment")
    def _onchange_to_pay_lines_adjust_amount(self):
        """Para pagos principales del bundle, amount siempre debe ser 0; evita que
        la lógica de account_payment_pro intente ajustar el amount y dispare la
        constraint _check_amount_in_main_payment."""
        main_payments = self.filtered("is_main_payment")
        main_payments.amount = 0
        main_payments.amount_exact = 0
        super(AccountPayment, self - main_payments)._onchange_to_pay_lines_adjust_amount()

    @api.onchange("currency_id")
    def _onchange_currency_recompute_amount(self):
        main_payments = self.filtered("is_main_payment")
        main_payments.previous_currency_id = main_payments.currency_id
        super(AccountPayment, self - main_payments)._onchange_currency_recompute_amount()

    @api.depends("main_payment_id")
    def _compute_counterpart_rate(self):
        super(AccountPayment, self)._compute_counterpart_rate()
        # si tenemos main payment tomamos el counterpart_rate de ahí, no es necesario que el usuario lo ingrese en los pagos linkeados y así evitamos inconsistencias.
        # solo lo podemos hacer si la moneda del pago es en moneda de la cia ya que el rate del "bundle" siempre va a estar definido entre counterpart y moneda de la cia.
        for rec in self.filtered(lambda x: x.main_payment_id and x.currency_id == x.company_currency_id):
            rec.counterpart_rate = rec.main_payment_id.counterpart_rate

    @api.depends("main_payment_id")
    def _compute_accounting_rate(self):
        super(AccountPayment, self)._compute_accounting_rate()
        for rec in self.filtered(lambda x: x.main_payment_id and x.currency_id == x.counterpart_currency_id):
            # Si B = C en ambos pagos, tomamos la tasa forzada del main como
            # fuente de verdad para mantener counterpart_rate alineado.
            if rec.main_payment_id.counterpart_rate and rec.accounting_rate != rec.main_payment_id.counterpart_rate:
                rec.accounting_rate = rec.main_payment_id.counterpart_rate
            else:
                rec.accounting_rate = rec.main_payment_id.accounting_rate

    @api.depends("main_payment_id.counterpart_currency_id")
    def _compute_counterpart_currency_id(self):
        for rec in self.filtered("main_payment_id"):
            rec.counterpart_currency_id = rec.main_payment_id.counterpart_currency_id
        super(AccountPayment, self - self.filtered("main_payment_id"))._compute_counterpart_currency_id()

    def _compute_payment_difference(self):
        linked = self.filtered("main_payment_id")
        for rec in linked:
            # Neteo de los linkeados vía payment_total_signed (una devolución resta, no suma).
            # payment_total viene en B2/destination_currency_id, misma moneda que selected_debt
            # y destination_currency_withholding_amount.
            total_linked_in_b = sum(rec.main_payment_id.link_payment_ids.mapped("payment_total_signed"))
            rec.payment_difference = (
                abs(rec.main_payment_id.to_pay_amount)
                - total_linked_in_b
                - rec.main_payment_id.destination_currency_withholding_amount
                - rec.main_payment_id.write_off_amount
            )
        super(AccountPayment, self - linked)._compute_payment_difference()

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

    def _get_bundle_payment_total(self, payment_bundle):
        # main_payment.payment_total already accumulates all link_payment_ids via
        # _compute_payment_total; summing the full bundle would double-count the links.
        if self.is_main_payment:
            return self.payment_total
        return super()._get_bundle_payment_total(payment_bundle)

    def _get_bundle_imputed_total(self, payment_bundle):
        if self.is_main_payment:
            return self.matched_amount + self.unmatched_amount
        return super()._get_bundle_imputed_total(payment_bundle)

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

        self._check_bundle_currency_consistency()

        # A payment turned into a main bundle payment after being posted keeps its old entry: drop it,
        # since _bypass_journal_entry only prevents creating a new one.
        self._bypass_journal_entry().move_id.filtered(lambda m: m.state == "draft").with_context(
            force_delete=True
        ).unlink()

        res = super(AccountPayment, self).action_post()
        for rec in self:
            # Determine the starting suffix number based on the highest numeric
            # suffix already present in linked payment names (e.g. "PAY00003 (2)").
            existing_names = rec.link_payment_ids.mapped("name")
            pattern = re.compile(r"\((\d+)\)\s*$")
            suffix_nums = [int(m.group(1)) for n in existing_names if n for m in [pattern.search(n)] if m]
            if suffix_nums:
                starting_suffix = max(suffix_nums)
            else:
                # Si no hay sufijos numéricos, arrancamos a partir de la cantidad de nombres no vacíos.
                starting_suffix = len([n for n in existing_names if n])

            next_num = starting_suffix + 1
            unnamed_payments = rec.link_payment_ids.filtered(lambda p: not p.name)
            for payment in unnamed_payments:
                payment.name = f"{rec.name} ({next_num})"
                next_num += 1

        draft_linked = self.filtered(lambda x: x.state != "draft").link_payment_ids.filtered(
            lambda x: x.state == "draft"
        )
        if draft_linked:
            draft_linked.action_post()

        # Envío diferido del recibo del main: acá los vinculados ya imputaron, así el
        # PDF sale con los comprobantes y no "A cuenta" (receiptbook lo saltea en el post).
        self.filtered("is_main_payment")._send_receiptbook_mail()

        return res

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
        active_links = self.link_payment_ids.filtered(lambda p: p.state != "cancel")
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
            lambda x: x.is_main_payment and not x.main_payment_id and not (x.write_off_amount or x.withholding_amount)
        )

    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        res = super()._prepare_move_lines_per_type(write_off_line_vals=write_off_line_vals, force_balance=force_balance)
        liquidity_lines = res.get("liquidity_lines", [])
        counterpart_lines = res.get("counterpart_lines", [])
        if not (self.is_main_payment and liquidity_lines and counterpart_lines):
            return res
        # The main payment amount is always zero, but since 20.0 the amount is the gross one and the core takes the
        # withholdings out of the liquidity line: the debt would get zero and the bundle journal the withholdings.
        # The main payment moves no money, so what the liquidity line carries settles the debt instead.
        counterpart = counterpart_lines[0]
        counterpart["balance"] += sum(line["balance"] for line in liquidity_lines)
        if counterpart.get("currency_id") == self.company_currency_id.id:
            counterpart["amount_currency"] = counterpart["balance"]
        elif counterpart.get("currency_id") == self.currency_id.id:
            counterpart["amount_currency"] += sum(line["amount_currency"] for line in liquidity_lines)
        else:
            withholding = self._get_withholding_amount_in(self.counterpart_currency_id, self.counterpart_rate or 1.0)
            sign = 1 if counterpart["balance"] >= 0 else -1
            counterpart["amount_currency"] += sign * withholding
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
            if len(move_ids) == 1:
                return move_ids._get_records_action(name=_("Journal Entry"))
            list_view = self.env.ref("l10n_ar_payment_bundle.view_account_move_bundle_list")
            return {
                "name": _("Journal Entry"),
                "type": "ir.actions.act_window",
                "res_model": "account.move",
                "view_mode": "list,form",
                "domain": [("id", "in", move_ids.ids)],
                "views": [(list_view.id, "list"), (False, "form")],
                "context": {"create": False},
            }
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

    def _compute_exchange_diff_move_ids(self):
        super()._compute_exchange_diff_move_ids()
        for rec in self.filtered("is_main_payment"):
            rec.exchange_diff_move_ids |= rec.link_payment_ids.mapped("exchange_diff_move_ids")
            rec.exchange_diff_move_count = len(rec.exchange_diff_move_ids)

    def _get_mached_payment(self):
        return super()._get_mached_payment() + self.link_payment_ids.ids

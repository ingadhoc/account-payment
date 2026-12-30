##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    financing_surcharge = fields.Monetary(compute="_compute_financing_surcharge")
    available_card_ids = fields.Many2many(
        "account.card", string="Cards", related="payment_method_line_id.available_card_ids"
    )
    card_id = fields.Many2one(
        "account.card", string="Card", compute="_compute_financing_plan", store=True, readonly=False
    )
    installment_id = fields.Many2one(
        "account.card.installment",
        string="Installment plan",
        compute="_compute_installment",
        store=True,
        readonly=False,
    )
    net_amount = fields.Monetary(
        string="Amount Without Surcharge", compute="_compute_net_amount", inverse="_inverse_net_amount"
    )

    @api.depends("available_card_ids", "payment_type")
    def _compute_financing_plan(self):
        for rec in self:
            if rec.card_id and rec.card_id not in rec.available_card_ids:
                # reset card in case avaiable cards change (payment method change)
                # the amount goes back to its net value first: with no plan the surcharge it
                # already carries would be read as net and charged again by the next plan
                net_amount = rec.net_amount
                rec.card_id = False
                rec.installment_id = False
                if rec.state == "draft" and rec.currency_id.compare_amounts(net_amount, rec.amount) != 0:
                    rec.amount = net_amount

    @api.depends("card_id.installment_ids")
    def _compute_installment(self):
        for rec in self:
            rec.installment_id = rec.card_id.installment_ids[:1]

    @api.depends("amount")
    def _compute_net_amount(self):
        for rec in self:
            product = rec.company_id._get_product_surcharge()
            taxes = product.taxes_id._filter_taxes_by_company(rec.company_id)
            net_amount = rec.amount / (rec.installment_id.surcharge_coefficient or 1)

            total_excluded = (
                taxes.filtered(lambda x: not x.price_include)
                .with_context(force_price_include=True)
                .compute_all(net_amount - rec.amount, currency=rec.currency_id)["total_excluded"]
            )
            total_included = taxes.filtered(lambda x: not x.price_include).compute_all(
                total_excluded, currency=rec.currency_id
            )["total_included"]

            rec.net_amount = rec.amount + total_included

    @api.onchange("installment_id")
    def _onchange_instalment(self):
        """no agregamos este onchange en el de _inverse_net_amount porque si no el amount se inicializa en cero.
        Eventualmente habria que mejorar esto. Se podria tal vez pasar el default por vista al net_amount tmb"""
        for rec in self:
            rec._inverse_net_amount()

    @api.onchange("net_amount")
    def _inverse_net_amount(self):
        for rec in self:
            product = rec.company_id._get_product_surcharge()
            taxes = product.taxes_id._filter_taxes_by_company(rec.company_id)
            amount = rec.net_amount * (rec.installment_id.surcharge_coefficient or 1) - rec.net_amount
            total_excluded = (
                taxes.filtered(lambda x: not x.price_include)
                .with_context(force_price_include=True)
                .compute_all(amount, currency=rec.currency_id)["total_excluded"]
            )
            total_included = taxes.filtered(lambda x: not x.price_include).compute_all(
                total_excluded, currency=rec.currency_id
            )["total_included"]
            rec.with_context(skip_account_move_synchronization=True).amount = rec.net_amount + total_included

    @api.model
    def default_get(self, default_fields):
        if self.env.context.get("open_invoice_payment", False):
            self = self.with_context(active_ids=None, active_model=None)
        return super().default_get(default_fields)

    @api.depends("net_amount")
    def _compute_financing_surcharge(self):
        for rec in self:
            rec.financing_surcharge = rec.amount - rec.net_amount

    def _get_surcharge_in_debt_currency(self):
        self.ensure_one()
        if self.counterpart_currency_id == self.destination_currency_id:
            amount = self.financing_surcharge * (self.counterpart_rate or 1.0)
        else:
            amount = self.financing_surcharge / (self.accounting_rate or 1.0)
        return self.destination_currency_id.round(amount)

    def _get_surcharge_journal(self):
        self.ensure_one()
        journal = self.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", self.company_id.id)], limit=1
        )
        if not journal:
            raise RedirectWarning(
                _(
                    'The company "%(company)s" has no active sales journal; it is needed to create the debit note of '
                    "the financial surcharge. Create or activate one.",
                    company=self.company_id.name,
                ),
                self.env.ref("account.action_account_journal_form").id,
                _("Go to the journals"),
            )
        return journal

    def action_post(self):
        """If we have a financial surcharge in the payments we need to auto create a debit note with the surcharge"""
        for rec in self.filtered(lambda p: p.financing_surcharge > 0):
            product = rec.company_id._get_product_surcharge()
            if not product:
                raise UserError(
                    "To validate payment with financing plan is necessary to have a product surcharge in the "
                    "company of the payment. Please check this in the Account Config"
                )
            # Obtengo las notas de debito relacionadas con el grupo de pago.
            # y computo la suma del precio toal del producto de surchage y si es menor al residual de las notas de debito
            # lo seteo como monto a facturar restandolo de el recargo caculado (esperado)
            related_debit_note = rec.to_pay_move_line_ids.mapped("move_id").filtered(
                lambda x: x.l10n_latam_document_type_id.internal_type == "debit_note"
            )
            surchage_products_total = sum(
                related_debit_note.mapped("line_ids").filtered(lambda x: x.product_id == product).mapped("price_total")
            )
            financing_surcharge = rec._get_surcharge_in_debt_currency()
            financing_surcharge_to_invoice = financing_surcharge - (
                min(surchage_products_total, sum(related_debit_note.mapped("amount_residual")))
            )

            if financing_surcharge_to_invoice > 0:
                taxes = product.taxes_id._filter_taxes_by_company(rec.company_id)
                # If we are registering a payment of a draft invoice then we need to remove the invoice from the debts of the payment
                # in order to be able to post/reconcile the payment (this is needed because in odoo 17 we are not able to reconcile
                # draft account.move. only can reconcile posted ones)
                move_line_ids = (
                    self.env.context.get("to_pay_move_line_ids")
                    if self.env.context.get("open_invoice_payment")
                    else False
                )
                move_lines = (
                    move_line_ids
                    and self.env["account.move.line"].browse(move_line_ids)
                    or self.env["account.move.line"]
                )
                if not move_lines:
                    move_lines = rec.to_pay_move_line_ids

                draft_invoices = move_lines and move_lines.mapped("move_id").filtered(lambda x: x.state == "draft")
                if draft_invoices:
                    amount_total = (
                        taxes.filtered(lambda x: not x.price_include)
                        .with_context(force_price_include=True)
                        .compute_all(financing_surcharge, currency=rec.destination_currency_id)["total_excluded"]
                    )
                    # we add the financing surcharge to the first draft invoice
                    draft_invoices[0].write(
                        {
                            "invoice_line_ids": [
                                (
                                    0,
                                    0,
                                    rec._prepare_financing_surcharge_vals(product, taxes, price_unit=amount_total),
                                )
                            ]
                        }
                    )
                    # remove draft invoice from debt
                    # for rec in self:
                    #     rec.to_pay_move_line_ids -= rec.to_pay_move_line_ids.filtered(
                    #         lambda aml: aml.move_id in draft_invoices
                    #     )
                else:
                    journal = rec._get_surcharge_journal()
                    surcharge_vals = rec._prepare_financing_surcharge_vals(
                        product, taxes, amount=financing_surcharge_to_invoice
                    )
                    surcharge_vals["journal_id"] = journal.id

                    wiz = (
                        self.env["account.payment.invoice.wizard"]
                        .with_context(is_automatic_subcharge=True, active_id=rec.id, internal_type="debit_note")
                        .create(surcharge_vals)
                    )
                    wiz._onchange_journal_id()
                    wiz.change_payment_group()
                    wiz.amount_total = financing_surcharge_to_invoice
                    wiz.confirm()
        return super().action_post()

    def _prepare_financing_surcharge_vals(self, product, taxes, amount=None, price_unit=None):
        vals = {
            "product_id": product.id,
            "tax_ids": [(6, 0, taxes.ids)],
        }
        if amount is not None:
            vals["amount_total"] = amount
        if price_unit is not None:
            vals["price_unit"] = price_unit
        return vals

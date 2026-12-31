# © 2016 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import Command, api, fields, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    open_move_line_ids = fields.One2many("account.move.line", compute="_compute_open_move_lines")
    pay_now_journal_id = fields.Many2one(
        "account.journal",
        "Pay now Journal",
        help="If you set a journal here, after invoice validation, the invoice"
        " will be automatically paid with this journal. As manual payment"
        "method is used, only journals with manual method are shown.",
        # use copy false for two reasons:
        # 1. when making refund it's safer to make pay now empty (specially if automatic refund validation is enable)
        # 2. on duplicating an invoice it's safer also
        copy=False,
    )

    def refresh_invoice_currency_rate(self):
        """The entry of a payment pro payment is built at the rate of the payment, so there is nothing to refresh:
        doing it would value its lines again at the rate of the day."""
        return super(
            AccountMove, self.filtered(lambda move: not move.origin_payment_id.use_payment_pro)
        ).refresh_invoice_currency_rate()

    @api.depends("line_ids.account_id.account_type", "line_ids.reconciled")
    def _compute_open_move_lines(self):
        for rec in self:
            rec.open_move_line_ids = rec.line_ids.filtered(
                lambda r: (
                    not r.reconciled
                    and r.parent_state == "posted"
                    and r.account_id.account_type in self.env["account.payment"]._get_valid_payment_account_types()
                )
            )

    def _get_payment_receipt_voucher_name(self):
        """Name for the 'imputed vouchers' column of our payment receipt format.

        Our format prints ``move_id.display_name``, which embeds the reference shortened to
        ~50 chars and cut with ``[...]``. When the company enables ``payment_receipt_full_ref`` we
        print the full reference instead.
        """
        self.ensure_one()
        if not self.company_id.payment_receipt_full_ref:
            return self.display_name
        name = self._get_move_display_name(show_ref=False)
        return name + (f" ({self.ref})" if self.ref else "")

    # Map explícito move_type → (payment_type, partner_type).
    # Se usa en pay_now() para setear el payment_type correcto desde el create,
    # evitando el truco de "crear inbound y flipear" que dejó de funcionar en v19
    # cuando _compute_selected_debt pasó a calcular el signo por payment_type en
    # lugar de partner_type (refactor tri-currency).
    _PAY_NOW_TYPE_MAP = {
        "in_invoice": ("outbound", "supplier"),
        "out_invoice": ("inbound", "customer"),
        "in_refund": ("inbound", "supplier"),
        "out_refund": ("outbound", "customer"),
    }

    def pay_now(self):
        for rec in self.filtered(
            lambda x: (
                x.pay_now_journal_id
                and x.state == "posted"
                and x.payment_state in ("not_paid", "partial")
                and x.move_type in self._PAY_NOW_TYPE_MAP
            )
        ):
            pay_journal = rec.pay_now_journal_id
            payment_type, partner_type = self._PAY_NOW_TYPE_MAP[rec.move_type]
            payment_method = pay_journal._get_manual_payment_method_id(payment_type)

            payment = (
                rec.env["account.payment"]
                .with_context(pay_now=True)
                .create(
                    {
                        "date": rec.invoice_date,
                        "partner_id": rec.commercial_partner_id.id,
                        "partner_type": partner_type,
                        "payment_type": payment_type,
                        "company_id": rec.company_id.id,
                        "journal_id": pay_journal.id,
                        "payment_method_id": payment_method.id,
                        "to_pay_move_line_ids": [Command.set(rec.open_move_line_ids.ids)],
                        "memo": rec.payment_reference,
                    }
                )
            )

            # payment_difference is in the debt currency (B2): the adjustment converts it
            # to the payment currency (A) before setting amount/amount_exact.
            payment.action_adjust_amount_for_difference()
            payment.action_post()
            rec.write({"matched_payment_ids": [(4, payment.id)]})

    @api.onchange("journal_id")
    def _onchange_journal_reset_pay_now(self):
        # while not always it should be reseted (only if changing company) it's not so usual to set pay now first
        # and then change journal
        self.pay_now_journal_id = False

    def button_draft(self):
        self.filtered(lambda x: x.state == "posted" and x.pay_now_journal_id).write({"pay_now_journal_id": False})
        return super().button_draft()

    def _check_draftable(self):
        """Block the reset to draft of the journal entry of a confirmed payment.

        Posting the entry again recomputes the withholdings, leaves them at zero and balances the
        move against the liquidity account of the journal, which the customer cannot fix easily.
        The supported path is resetting the payment, which recomputes everything that depends on
        it: ``account.payment.action_draft`` sets the payment to draft before calling
        ``button_draft``, so this only blocks entering from the entry itself. Like ``force_delete``
        in the core ondeletes, ``force_payment_entry_draft`` stays the programmatic way out.
        """
        payments = (
            self.env["account.payment"]
            if self.env.context.get("force_payment_entry_draft")
            else self.origin_payment_id.filtered(lambda payment: payment.state not in ("draft", "canceled"))
        )
        if payments:
            raise UserError(
                self.env._(
                    "You cannot reset to draft the journal entry of a payment while the payment is confirmed. "
                    "Reset the payment to draft instead.\n"
                    "Payments:\n%s",
                    "\n".join("* %s" % payment.display_name for payment in payments),
                )
            )
        return super()._check_draftable()

    def _post(self, soft=False):
        res = super()._post(soft=soft)
        self.pay_now()
        return res

    def _search_default_journal(self):
        if self.env.context.get("default_company_id"):
            self.env = self.env(context=dict(self.env.context, allowed_company_ids=self.company_id.ids))
        return super()._search_default_journal()

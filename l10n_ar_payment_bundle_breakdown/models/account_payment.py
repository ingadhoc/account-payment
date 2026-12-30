##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################

from collections import defaultdict

from odoo import _, api, models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    @api.depends(
        "link_payment_ids.payment_total",
        "link_payment_ids.counterpart_currency_amount",
        "withholding_amount",
    )
    def _compute_breakdown_difference(self):
        return super()._compute_breakdown_difference()

    def _is_in_payment_bundle(self):
        # The main payment is broken down; the linked ones only carry the money.
        self.ensure_one()
        return bool(self.main_payment_id)

    def _get_breakdown_unavailable_reason(self):
        self.ensure_one()
        if self.main_payment_id:
            return _("This payment is part of a multiple payment: the amount is broken down in the main payment.")
        return super()._get_breakdown_unavailable_reason()

    def _get_amount_to_break_down(self):
        self.ensure_one()
        if not self.is_main_payment:
            return super()._get_amount_to_break_down()
        currency = self.counterpart_currency_id
        if currency in (self.destination_currency_id, self.company_currency_id):
            # It already adds the linked payments and the withholdings.
            return self.payment_total
        # The entry of the main payment only carries its withholdings: add what the entry of each linked one carries.
        withholdings = currency.round(self._get_withholding_amount_in(currency, self.counterpart_rate or 1.0))
        return withholdings + sum(link._get_amount_to_break_down() for link in self.link_payment_ids)

    def _get_breakdown_label(self):
        self.ensure_one()
        if self.is_main_payment and not (self.name and self.name != "/"):
            return f"{self.partner_id.display_name} ({self.destination_currency_id.format(self.payment_total)})"
        return super()._get_breakdown_label()

    def _check_breakdown(self):
        for main in self.filtered(lambda payment: payment.is_main_payment and payment.breakdown_ids):
            if opposite := main.link_payment_ids.filtered(
                lambda link, main=main: link.payment_type != main.payment_type
            ):
                raise UserError(
                    _(
                        "%(payment)s has a breakdown, but these payments go the other way: %(links)s. "
                        "Remove them or remove the breakdown.",
                        payment=main._get_breakdown_label(),
                        links=", ".join(
                            link.name
                            if link.name and link.name != "/"
                            else f"{link.journal_id.name} ({link.currency_id.format(link.amount)})"
                            for link in opposite
                        ),
                    )
                )
        return super()._check_breakdown()

    def action_post(self):
        # Their entries may keep the split of an earlier breakdown: each one is split again when posted.
        self.filtered(lambda payment: payment.is_main_payment and payment.state == "draft").link_payment_ids.filtered(
            lambda link: link.state == "draft"
        )._merge_breakdown_counterparts()
        return super().action_post()

    def _has_breakdown(self):
        self.ensure_one()
        return super()._has_breakdown() or bool(self.main_payment_id.breakdown_ids)

    def _get_breakdown_split(self, counterpart, raise_on_mismatch=True):
        main = self.main_payment_id or self
        if not main.is_main_payment:
            return super()._get_breakdown_split(counterpart, raise_on_mismatch=raise_on_mismatch)
        # Each entry of the bundle takes what the debts still have to receive, in proportion to it.
        received = defaultdict(float)
        other_moves = ((main | main.link_payment_ids) - self).move_id.filtered(
            lambda move: move.state in ("draft", "posted")
        )
        for line in other_moves.line_ids.filtered("breakdown_debt_line_id"):
            received[line.breakdown_debt_line_id] += abs(line.amount_currency)
        currency = counterpart.currency_id
        to_receive = [(line.move_line_id, line.amount - received[line.move_line_id]) for line in main.breakdown_ids]
        to_receive = [(debt, amount) for debt, amount in to_receive if currency.compare_amounts(amount, 0) > 0]
        total_to_receive = sum(amount for _debt, amount in to_receive)
        if not to_receive:
            return []
        total = abs(counterpart.amount_currency)
        split = [(debt, currency.round(total * amount / total_to_receive)) for debt, amount in to_receive[:-1]]
        # The last debt takes the rounding, so the parts add up to the counterpart.
        split.append((to_receive[-1][0], currency.round(total - sum(amount for _debt, amount in split))))
        return [(debt, amount) for debt, amount in split if not currency.is_zero(amount)]

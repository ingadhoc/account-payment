##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import BreakdownCommon


@tagged("post_install", "-at_install")
class TestBreakdownPosting(BreakdownCommon):
    def test_each_part_goes_to_its_debt(self):
        debts = self._debt(80000) + self._debt(80000)
        payment = self._payment(100000, debts)
        self._break_down(payment, [60000, 40000])
        payment.action_post()
        counterparts = self._counterparts(payment)
        self.assertEqual(counterparts.mapped("balance"), [-60000, -40000])
        self.assertEqual(counterparts.breakdown_debt_line_id, debts)
        self.assertTrue(all(counterparts.mapped("reconciled")))
        self.assertResiduals(debts, [20000, 40000])

    def test_payment_without_breakdown_is_unchanged(self):
        debts = self._debt(80000) + self._debt(80000)
        payment = self._payment(100000, debts)
        payment.action_post()
        self.assertEqual(len(self._counterparts(payment)), 1)
        self.assertEqual(sorted(abs(debt.amount_residual) for debt in debts), [0, 60000])

    def test_supplier_payment_with_credit_card(self):
        card_journal = self.env["account.journal"].create({"name": "Card BD", "type": "credit", "code": "CRDBD"})
        card_journal.outbound_payment_method_line_ids.payment_account_id = card_journal.default_account_id
        debts = self._debt(50000, "in_invoice") + self._debt(50000, "in_invoice")
        payment = self._payment(70000, debts, payment_type="outbound", journal_id=card_journal.id)
        self.assertEqual(payment.outstanding_account_id.account_type, "liability_credit_card")
        self._break_down(payment, [20000, 50000])
        payment.action_post()
        self.assertEqual(payment.move_id.state, "posted")
        counterparts = self._counterparts(payment)
        self.assertEqual(counterparts.mapped("balance"), [20000, 50000])
        self.assertTrue(all(counterparts.mapped("reconciled")))
        self.assertResiduals(debts, [30000, 0])

    def test_two_own_checks_against_three_bills(self):
        checks_account = self.env["account.account"].create(
            {
                "name": "Deferred Checks BD",
                "code": "BDDEFCHK",
                "account_type": "asset_current",
                "reconcile": True,
                "company_ids": [Command.set(self.company.ids)],
            }
        )
        own_checks = self.env["account.payment.method.line"].create(
            {
                "payment_method_id": self.env.ref("l10n_latam_check.account_payment_method_own_checks").id,
                "name": "Own Checks",
                "payment_account_id": checks_account.id,
                "journal_id": self.bank_journal.id,
            }
        )
        debts = self._debt(50000, "in_invoice") + self._debt(50000, "in_invoice") + self._debt(50000, "in_invoice")
        payment = self._payment(
            100000,
            debts,
            payment_type="outbound",
            payment_method_line_id=own_checks.id,
            l10n_latam_new_check_ids=[
                Command.create({"name": "00000101", "amount": 70000, "payment_date": self.today}),
                Command.create({"name": "00000102", "amount": 30000, "payment_date": self.today}),
            ],
        )
        self._break_down(payment, [50000, 30000, 20000])
        payment.action_post()
        liquidity = payment.move_id.line_ids.filtered("l10n_latam_check_ids")
        self.assertEqual(sorted(liquidity.mapped("balance")), [-70000, -30000])
        self.assertResiduals(debts, [0, 20000, 30000])

    def test_foreign_currency_debts_with_exchange_difference(self):
        yesterday = fields.Date.subtract(self.today, days=1)
        self._set_rate(yesterday, 1100)
        self._set_rate(self.today, 1200)
        debts = self._debt(1000, currency=self.foreign_currency, date=yesterday) + self._debt(
            1000, currency=self.foreign_currency, date=yesterday
        )
        payment = self._payment(1, debts)
        self.assertEqual(payment.counterpart_currency_id, self.foreign_currency)
        payment.counterpart_rate = 1 / 1200
        payment.counterpart_currency_amount = 1000
        self._break_down(payment, [600, 400])
        payment.action_post()
        counterparts = self._counterparts(payment)
        self.assertEqual(counterparts.mapped("amount_currency"), [-600, -400])
        self.assertEqual(counterparts.mapped("balance"), [-720000, -480000])
        self.assertResiduals(debts, [400, 600], field="amount_residual_currency")
        self.assertResiduals(debts, [440000, 660000])

    def test_foreign_currency_rounding_goes_to_the_last_part(self):
        self._set_rate(self.today, 1000)
        debts = (
            self._debt(1000, currency=self.foreign_currency)
            + self._debt(1000, currency=self.foreign_currency)
            + self._debt(1000, currency=self.foreign_currency)
        )
        payment = self._payment(1, debts)
        # 1000 at 1000.001 is 1000001: a third of it does not round to the cent.
        payment.counterpart_rate = 1 / 1000.001
        payment.counterpart_currency_amount = 1000
        self._break_down(payment, [333.33, 333.33, 333.34])
        payment.action_post()
        counterparts = self._counterparts(payment)
        self.assertEqual(counterparts.mapped("amount_currency"), [-333.33, -333.33, -333.34])
        self.assertEqual(counterparts.mapped("balance"), [-333330.33, -333330.33, -333340.34])
        self.assertResiduals(debts, [666.67, 666.67, 666.66], field="amount_residual_currency")

    def test_credit_note_reconciles_with_remaining_debt(self):
        invoice = self._debt(100000)
        credit_note = self._debt(30000, "out_refund")
        payment = self._payment(70000, invoice + credit_note)
        self._break_down(payment, [70000])
        payment.action_post()
        self.assertResiduals(invoice + credit_note, [0, 0])


@tagged("post_install", "-at_install")
class TestBreakdownBlocks(BreakdownCommon):
    def setUp(self):
        super().setUp()
        self.debts = self._debt(80000) + self._debt(80000)
        self.payment = self._payment(100000, self.debts)
        self._break_down(self.payment, [60000, 40000])

    def test_debt_no_longer_selected(self):
        self.payment.to_pay_move_line_ids = [Command.unlink(self.debts[1].id)]
        with self.assertRaisesRegex(UserError, "does not add up"):
            self.payment.action_post()

    def test_debt_paid_by_another_payment_in_between(self):
        self._payment(50000, self.debts[0]).action_post()
        with self.assertRaisesRegex(UserError, "more than they owe"):
            self.payment.action_post()

    def test_write_off_added_after_the_breakdown(self):
        self.payment.write_off_amount = 10
        with self.assertRaisesRegex(UserError, "does not add up"):
            self.payment.action_post()

    def test_back_to_draft_and_edit(self):
        self.payment.action_post()
        self.payment.action_draft()
        # A change the core synchronizes to the entry keeps the parts.
        self.payment.date = fields.Date.add(self.today, days=1)
        self.assertEqual(self._counterparts(self.payment).mapped("balance"), [-60000, -40000])
        # A new amount leaves the breakdown out of date: a single counterpart and the posting blocked.
        self.payment.amount = 110000
        self.assertEqual(self._counterparts(self.payment).mapped("balance"), [-110000])
        with self.assertRaisesRegex(UserError, "does not add up"):
            self.payment.action_post()
        self._break_down(self.payment, [70000, 40000])
        self.payment.action_post()
        self.assertResiduals(self.debts, [10000, 40000])

    def test_failed_post_does_not_consume_receiptbook_number(self):
        if "receiptbook_id" not in self.payment._fields or not self.payment.receiptbook_id:
            self.skipTest("account_payment_pro_receiptbook is not installed")
        sequence = self.payment.receiptbook_id.sequence_id
        expected_number = sequence.get_next_char(sequence.number_next_actual)
        self.payment.amount = 110000
        with self.assertRaisesRegex(UserError, "does not add up"):
            self.payment.action_post()
        self._break_down(self.payment, [70000, 40000])
        self.payment.action_post()
        self.assertIn(expected_number, self.payment.name)

    def _early_discount_debts(self):
        if "early_discount_apply" not in self.env["account.payment"]._fields:
            self.skipTest("account_payment_early_discount is not installed")
        term = self.env["account.payment.term"].create(
            {
                "name": "5% within 10 days",
                "early_discount": True,
                "discount_percentage": 5,
                "discount_days": 10,
                "early_pay_discount_computation": "included",
                "line_ids": [Command.create({"value": "percent", "value_amount": 100, "nb_days": 30})],
            }
        )
        self.partner.property_payment_term_id = term
        return self._debt(1000) + self._debt(1000)

    def test_early_discount_blocks_the_breakdown(self):
        debts = self._early_discount_debts()
        payment = self._payment(1000, debts)
        with self.assertRaisesRegex(UserError, "early payment discount"):
            payment.action_start_breakdown()
        # Amounts typed before the discount applied can't be posted either.
        self._break_down(payment, [600, 400])
        with self.assertRaisesRegex(UserError, "early payment discount"):
            payment.action_post()

    def test_excluding_the_early_discount_allows_the_breakdown(self):
        debts = self._early_discount_debts()
        payment = self._payment(1000, debts, early_discount_apply=False)
        payment.action_start_breakdown()
        self._break_down(payment, [600, 400])
        payment.action_post()
        self.assertResiduals(debts, [400, 600])

    def test_a_customer_refund_has_no_debts_to_break_down(self):
        self.assertTrue(self.payment.breakdown_available)
        refund = self._payment(100000, self.debts, payment_type="outbound", partner_type="customer")
        self.assertFalse(refund.breakdown_available)

    def _bundle_method_line(self):
        if "is_main_payment" not in self.env["account.payment"]._fields:
            self.skipTest("l10n_ar_payment_bundle is not installed")
        journal = self.env["account.journal"].browse(self.company._get_bundle_journal("inbound"))
        if not journal:
            self.skipTest("the company has no journal for multiple payments")
        return journal.inbound_payment_method_line_ids.filtered(lambda line: line.code == "payment_bundle")

    def test_multiple_payments_cant_be_broken_down(self):
        method_line = self._bundle_method_line()
        main = self._payment(0, self.debts, journal_id=method_line.journal_id.id, payment_method_line_id=method_line.id)
        self.assertTrue(main.is_main_payment)
        self.assertFalse(main.breakdown_available)
        with self.assertRaisesRegex(UserError, "Multiple payments"):
            main.action_start_breakdown()
        linked = self._payment(100000, self.debts, main_payment_id=main.id)
        self.assertFalse(linked.breakdown_available)

    def test_payment_turned_into_a_multiple_one(self):
        method_line = self._bundle_method_line()
        self.payment.write({"journal_id": method_line.journal_id.id, "payment_method_line_id": method_line.id})
        self._payment(100000, self.debts, main_payment_id=self.payment.id)
        with self.assertRaisesRegex(UserError, "multiple payments"):
            self.payment.action_post()
        self.assertFalse(self.payment.name)
        self.payment.action_remove_breakdown()
        self.payment.action_post()
        # Without the breakdown one debt is settled and the other takes the rest, as always.
        self.assertEqual(sorted(self.debts.mapped("amount_residual")), [0, 60000])


@tagged("post_install", "-at_install")
class TestBreakdownCompanyCurrency(BreakdownCommon):
    """The company reconciles in its own currency: the payment total is in it, whatever the debt currency."""

    def setUp(self):
        super().setUp()
        if "reconcile_on_company_currency" not in self.company._fields:
            self.skipTest("account_ux is not installed")
        # saas_client_account only allows it in companies of Argentina.
        self.company.write({"country_id": self.env.ref("base.ar").id, "reconcile_on_company_currency": True})
        # Some localizations take the rate of the day before.
        self._set_rate(fields.Date.subtract(self.today, days=10), 1100)
        self._set_rate(fields.Date.subtract(self.today, days=3), 1200)

    def _foreign_debts(self, date=None):
        return self._debt(1000, currency=self.foreign_currency, date=date) + self._debt(
            1000, currency=self.foreign_currency, date=date
        )

    def _pay(self, amount, debts, **vals):
        return self._payment(amount, debts, counterpart_currency_id=self.foreign_currency.id, **vals)

    def test_debts_in_foreign_currency(self):
        debts = self._foreign_debts()
        payment = self._pay(1200000, debts)
        self.assertEqual(payment.destination_currency_id, self.currency)
        self._break_down(payment, [600, 300])
        self.assertEqual(payment.breakdown_difference, 100)
        self._break_down(payment, [600, 400])
        payment.action_post()
        self.assertEqual(self._counterparts(payment).mapped("balance"), [-720000, -480000])
        self.assertResiduals(debts, [480000, 720000])

    def test_payment_in_the_foreign_currency(self):
        debts = self._foreign_debts()
        journal = self.bank_journal.copy({"currency_id": self.foreign_currency.id, "code": "BNKFC"})
        journal.inbound_payment_method_line_ids.payment_account_id = self.outstanding_account.copy({"code": "BDOUT"})
        payment = self._pay(1000, debts, journal_id=journal.id)
        self._break_down(payment, [600, 400])
        payment.action_post()
        self.assertResiduals(debts, [480000, 720000])

    def test_with_write_off(self):
        debts = self._foreign_debts()
        write_off_type = self.env["account.write_off.type"].create(
            {"name": "Rounding BD", "label": "Rounding", "account_id": self.outstanding_account.id}
        )
        payment = self._pay(1200000, debts, write_off_type_id=write_off_type.id, write_off_amount=12000)
        self._break_down(payment, [600, 400])
        self.assertFalse(payment.breakdown_mismatch)
        payment.action_post()
        # The write-off is spread with the same proportion.
        self.assertResiduals(debts, [1200000 - 727200, 1200000 - 484800])

    def test_debts_in_company_currency(self):
        debts = self._foreign_debts()
        payment = self._payment(1200000, debts, counterpart_currency_id=self.currency.id)
        self._break_down(payment, [720000, 480000])
        payment.action_post()
        self.assertResiduals(debts, [480000, 720000])

    def test_what_a_debt_owes_is_in_company_currency(self):
        """1000 owed at 1100 are 1100000: 1000 paid at 1200 are more than that."""
        debts = self._foreign_debts(date=fields.Date.subtract(self.today, days=6))
        payment = self._pay(1200000, debts)
        self._break_down(payment, [1000, 0])
        with self.assertRaisesRegex(UserError, "more than they owe") as error:
            payment.action_post()
        # The form shows 1000 owed and 1000 allocated: the message has the amounts that were compared.
        for amount in (1100000, 1200000):
            self.assertIn(self.currency.format(amount), str(error.exception))
        self._break_down(payment, [900, 100])
        payment.action_post()
        self.assertResiduals(debts, [20000, 980000])

    def test_amount_that_does_not_convert_exactly(self):
        """1000000 at 1200 are USD 833.33, so each dollar of the breakdown is worth a bit more than 1200."""
        debts = self._debt(333.33, currency=self.foreign_currency) + self._debt(1000, currency=self.foreign_currency)
        payment = self._pay(1000000, debts)
        self._break_down(payment, [333.33, 500])
        payment.action_post()
        # The first debt is settled and what the rounding leaves over goes to the other one.
        self.assertResiduals(debts, [0, 599996])
        self.assertTrue(all(self._counterparts(payment).mapped("reconciled")))

    def test_the_column_is_in_the_debt_currency_of_the_payment(self):
        debts = self._foreign_debts()
        payment = self._payment(1200000, debts, counterpart_currency_id=self.currency.id)
        lines = {"to_pay_move_line_ids": {"fields": {"breakdown_currency_id": {"fields": {"display_name": {}}}}}}
        self.env.invalidate_all()
        read = payment.web_read(lines)[0]["to_pay_move_line_ids"]
        self.assertEqual({line["breakdown_currency_id"]["id"] for line in read}, {self.currency.id})
        # Changing the currency in the form refreshes the column before saving.
        values = {"counterpart_currency_id": self.foreign_currency.id}
        commands = payment.onchange(values, ["counterpart_currency_id"], {"counterpart_currency_id": {}, **lines})[
            "value"
        ]["to_pay_move_line_ids"]
        self.assertEqual({command[1] for command in commands}, set(debts.ids))
        self.assertEqual(
            {command[2]["breakdown_currency_id"]["id"] for command in commands}, {self.foreign_currency.id}
        )

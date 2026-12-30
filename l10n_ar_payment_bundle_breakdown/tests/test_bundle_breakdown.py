##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################

from odoo import Command
from odoo.addons.account_payment_pro_breakdown.tests.common import BreakdownCommon
from odoo.exceptions import UserError
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestBundleBreakdown(BreakdownCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bundle_journal_id = cls.company._get_bundle_journal("inbound")
        if bundle_journal_id:
            cls.bundle_journal = cls.env["account.journal"].browse(bundle_journal_id)
        else:
            cls.bundle_journal = cls.env["account.journal"].create(
                {"name": "Payment Bundle BD", "type": "cash", "code": "PBUBD"}
            )
        cls.bundle_method_line = cls.bundle_journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "payment_bundle"
        )[:1]
        # with account_multi_store, reconcile() only accepts journals of the same store as the debt
        if "store_id" in cls.env["account.journal"]._fields:
            (cls.bundle_journal | cls.bank_journal).store_id = cls.sale_journal.store_id

    def _bundle(self, debts, amounts, **vals):
        """A main payment on the debts, with a linked payment from the bank for each amount."""
        main = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "journal_id": self.bundle_journal.id,
                "payment_method_line_id": self.bundle_method_line.id,
                "date": self.today,
                "amount": 0,
                "to_pay_move_line_ids": [Command.set(debts.ids)],
                **vals,
            }
        )
        for amount in amounts:
            self._link(main, amount)
        return main

    def _link(self, main, amount, payment_type="inbound"):
        return self.env["account.payment"].create(
            {
                "payment_type": payment_type,
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "journal_id": self.bank_journal.id,
                "date": self.today,
                "amount": amount,
                "main_payment_id": main.id,
            }
        )

    def _bundle_counterparts(self, main):
        return (main | main.link_payment_ids).move_id.line_ids.filtered(
            lambda line: line.account_id.account_type in ("asset_receivable", "liability_payable")
        )

    def test_linked_payments_cant_be_broken_down(self):
        debts = self._debt(80000) + self._debt(80000)
        main = self._bundle(debts, [60000])
        linked = main.link_payment_ids
        self.assertFalse(linked.breakdown_available)
        with self.assertRaisesRegex(UserError, "broken down in the main payment"):
            linked.action_start_breakdown()

    def test_money_of_each_payment_is_split(self):
        debts = self._debt(80000) + self._debt(80000)
        main = self._bundle(debts, [60000, 40000])
        self.assertTrue(main.breakdown_available)
        self._break_down(main, [60000, 40000])
        self.assertFalse(main.breakdown_mismatch)
        main.action_post()
        self.assertResiduals(debts, [20000, 40000])
        self.assertTrue(all(self._bundle_counterparts(main).mapped("reconciled")))

    def test_write_off_of_the_main_payment(self):
        debts = self._debt(80000) + self._debt(80000)
        write_off_type = self.env["account.write_off.type"].create(
            {"name": "Rounding BD", "label": "Rounding", "account_id": self.outstanding_account.id}
        )
        main = self._bundle(debts, [60000, 40000], write_off_type_id=write_off_type.id, write_off_amount=2000)
        self._break_down(main, [60000, 42000])
        self.assertFalse(main.breakdown_mismatch)
        main.action_post()
        self.assertResiduals(debts, [20000, 38000])
        self.assertTrue(all(self._bundle_counterparts(main).mapped("reconciled")))

    def test_debts_in_foreign_currency(self):
        self._set_rate(self.today, 1200)
        debts = self._debt(1000, currency=self.foreign_currency) + self._debt(2000, currency=self.foreign_currency)
        main = self._bundle(debts, [1200000, 1200000], counterpart_currency_id=self.foreign_currency.id)
        self._break_down(main, [500, 1500])
        self.assertFalse(main.breakdown_mismatch)
        main.action_post()
        self.assertResiduals(debts, [500, 500], field="amount_residual_currency")

    def test_linked_payment_changed_after_breaking_down(self):
        debts = self._debt(80000) + self._debt(80000)
        main = self._bundle(debts, [60000, 40000])
        self._break_down(main, [60000, 40000])
        main.link_payment_ids[1].amount = 30000
        self.assertTrue(main.breakdown_mismatch)
        with self.assertRaisesRegex(UserError, "does not add up"):
            main.action_post()

    def test_payment_the_other_way(self):
        debts = self._debt(80000) + self._debt(80000)
        main = self._bundle(debts, [60000, 50000])
        self._link(main, 10000, payment_type="outbound")
        self._break_down(main, [60000, 40000])
        with self.assertRaisesRegex(UserError, "go the other way"):
            main.action_post()

    def test_back_to_draft_and_posted_again(self):
        debts = self._debt(80000) + self._debt(80000)
        main = self._bundle(debts, [60000, 40000])
        self._break_down(main, [60000, 40000])
        main.action_post()
        main.action_draft()
        self.assertResiduals(debts, [80000, 80000])
        main.action_post()
        self.assertResiduals(debts, [20000, 40000])
        self.assertTrue(all(self._bundle_counterparts(main).mapped("reconciled")))

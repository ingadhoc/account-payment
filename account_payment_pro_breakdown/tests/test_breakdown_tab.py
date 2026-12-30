##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################

from lxml import etree
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import BreakdownCommon


@tagged("post_install", "-at_install")
class TestBreakdownTab(BreakdownCommon):
    def setUp(self):
        super().setUp()
        self.debts = self._debt(80000) + self._debt(80000)
        self.payment = self._payment(100000, self.debts)

    def _column(self, payment):
        """What the web client shows in the column."""
        payment.env.invalidate_all()
        data = payment.web_read({"to_pay_move_line_ids": {"fields": {"breakdown_amount": {}}}})
        return {debt["id"]: debt["breakdown_amount"] for debt in data[0]["to_pay_move_line_ids"]}

    def _onchange(self, payment, values, amounts):
        """The onchange the web client sends when an amount is typed in a debt."""
        commands = [Command.update(debt.id, {"breakdown_amount": amount}) for debt, amount in amounts.items()]
        spec = {
            "to_pay_move_line_ids": {"fields": {"breakdown_amount": {}}},
            "amount": {},
            "breakdown_difference": {},
            "breakdown_mismatch": {},
        }
        return payment.onchange({**values, "to_pay_move_line_ids": commands}, ["to_pay_move_line_ids"], spec)["value"]

    def test_the_form_has_the_column(self):
        """A second list inside the debts field, added by another module, would hide the column."""
        view_id = self.env.ref("account_payment_pro.view_account_payment_form").inherit_id.id
        arch = self.env["account.payment"].get_view(view_id, "form")["arch"]
        lists = etree.fromstring(arch).xpath("//page[@name='debts']/field[@name='to_pay_move_line_ids']/list")
        self.assertEqual(len(lists), 1)
        self.assertTrue(lists[0].xpath("field[@name='breakdown_amount']"))

    def test_amounts_are_saved_per_payment(self):
        other = self._payment(50000, self.debts)
        self._break_down(self.payment, [60000, 40000])
        self.assertEqual(self._column(self.payment), dict(zip(self.debts.ids, [60000, 40000])))
        self.assertEqual(self._column(other), dict.fromkeys(self.debts.ids, 0))
        self._break_down(self.payment, [0, 40000])
        self.assertEqual(self.payment.breakdown_ids.move_line_id, self.debts[1])

    def test_amounts_on_a_new_payment(self):
        payment = self._payment(
            100000,
            self.debts,
            to_pay_move_line_ids=[
                Command.set(self.debts.ids),
                Command.update(self.debts[0].id, {"breakdown_amount": 60000}),
                Command.update(self.debts[1].id, {"breakdown_amount": 40000}),
            ],
        )
        payment.action_post()
        self.assertResiduals(self.debts, [20000, 40000])

    def test_typing_shows_the_difference_and_keeps_the_amount(self):
        self._break_down(self.payment, [60000, 40000])
        previous = {"breakdown_difference": 40000, "breakdown_mismatch": True}
        value = self._onchange(self.payment, previous, {self.debts[1]: 30000})
        self.assertTrue(value["breakdown_mismatch"])
        self.assertEqual(value["breakdown_difference"], 10000)
        self.assertEqual(set(value), {"breakdown_difference", "breakdown_mismatch"})

    def test_typing_after_adding_a_debt_without_saving(self):
        new_debt = self._debt(50000)
        spec = {"to_pay_move_line_ids": {"fields": {"breakdown_amount": {}}}, "amount": {}, "breakdown_debts_key": {}}
        spec |= {"breakdown_difference": {}}
        added = {"to_pay_move_line_ids": [Command.link(new_debt.id)]}
        key = self.payment.onchange(added, ["to_pay_move_line_ids"], spec)["value"]["breakdown_debts_key"]
        self.assertIn(str(new_debt.id), key)
        typed = {
            "breakdown_debts_key": key,
            "to_pay_move_line_ids": [
                Command.link(new_debt.id),
                Command.update(new_debt.id, {"breakdown_amount": 30000}),
            ],
        }
        # Each onchange of the web client is a request of its own.
        self.env.invalidate_all()
        value = self.payment.onchange(typed, ["to_pay_move_line_ids"], spec)["value"]
        self.assertEqual(value, {"breakdown_difference": 70000})

    def test_mismatch_can_be_saved_but_not_posted(self):
        self._break_down(self.payment, [60000, 30000])
        with self.assertRaisesRegex(UserError, "does not add up"):
            self.payment.action_post()

    def test_a_debt_cant_receive_more_than_it_owes(self):
        self._break_down(self.payment, [90000, 10000])
        with self.assertRaisesRegex(UserError, "more than they owe"):
            self.payment.action_post()

    def test_a_debt_at_zero_is_not_touched(self):
        self.payment.amount = 80000
        self._break_down(self.payment, [0, 80000])
        self.payment.action_post()
        self.assertResiduals(self.debts, [80000, 0])

    def test_add_all_keeps_the_amounts(self):
        self._break_down(self.payment, [60000, 40000])
        new_debt = self._debt(50000)
        self.payment.action_add_all()
        self.assertEqual(self._column(self.payment), {self.debts[0].id: 60000, self.debts[1].id: 40000, new_debt.id: 0})

    def test_remove_all_drops_the_breakdown(self):
        self._break_down(self.payment, [60000, 40000])
        self.payment.remove_all()
        self.assertFalse(self.payment.breakdown_ids)

    def test_button_shows_the_column_and_removing_clears_it(self):
        self.assertFalse(self.payment.use_breakdown)
        self.payment.action_start_breakdown()
        self.assertTrue(self.payment.use_breakdown)
        self._break_down(self.payment, [60000, 40000])
        self.payment.action_remove_breakdown()
        self.assertFalse(self.payment.use_breakdown)
        self.assertEqual(self._column(self.payment), dict.fromkeys(self.debts.ids, 0))
        self.assertEqual(self.payment.to_pay_move_line_ids, self.debts)

    def test_amounts_stay_after_posting(self):
        self._break_down(self.payment, [60000, 40000])
        self.payment.action_post()
        self.payment.env.invalidate_all()
        data = self.payment.web_read({"matched_move_line_ids": {"fields": {"breakdown_amount": {}}}})[0]
        amounts = {debt["id"]: debt["breakdown_amount"] for debt in data["matched_move_line_ids"]}
        self.assertEqual(amounts, dict(zip(self.debts.ids, [60000, 40000])))
        self.payment.action_draft()
        self.assertEqual(self._column(self.payment), amounts)

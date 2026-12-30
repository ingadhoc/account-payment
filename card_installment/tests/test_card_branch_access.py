from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestCardBranchAccess(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env["res.company"].create({"name": "Parent"})
        cls.branch, cls.sibling = cls.env["res.company"].create(
            [{"name": name, "parent_id": cls.parent.id} for name in ("Branch", "Sibling")]
        )
        cls.parent_card, cls.branch_card, cls.sibling_card = cls.env["account.card"].create(
            [
                {
                    "name": company.name,
                    "company_id": company.id,
                    "installment_ids": [Command.create({"name": "3", "divisor": 3})],
                }
                for company in (cls.parent, cls.branch, cls.sibling)
            ]
        )
        cls.cards = cls.parent_card + cls.branch_card + cls.sibling_card
        cls.branch_user = new_test_user(
            cls.env,
            login="branch_cards",
            groups="account.group_account_invoice",
            company_id=cls.branch.id,
            company_ids=[Command.set(cls.branch.ids)],
        )

    def test_branch_reads_the_cards_of_its_parent(self):
        """A user of the branch uses its own cards and the ones of the parent, not those of another branch."""
        visible = self.parent_card + self.branch_card
        cards = self.env["account.card"].with_user(self.branch_user).search([("id", "in", self.cards.ids)])
        self.assertEqual(cards, visible)
        plans = (
            self.env["account.card.installment"].with_user(self.branch_user).search([("card_id", "in", self.cards.ids)])
        )
        self.assertEqual(plans, visible.installment_ids)

    def test_branch_cannot_edit_the_cards_of_its_parent(self):
        self.branch_card.with_user(self.branch_user).name = "New name"
        with self.assertRaises(AccessError):
            self.parent_card.with_user(self.branch_user).name = "New name"
        with self.assertRaises(AccessError):
            self.parent_card.installment_ids.with_user(self.branch_user).surcharge_coefficient = 2

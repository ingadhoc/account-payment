##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestBundleFinancialSurcharge(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        # no taxes on the surcharge product: what is under test is the net amount, not the rounding
        cls.surcharge_product = cls.env["product.product"].create(
            {"name": "Financial Surcharge", "type": "service", "taxes_id": [Command.clear()]}
        )
        cls.company.product_surcharge_id = cls.surcharge_product

        # the bundle journal is the one the module builds on install; the test company is created
        # after that, so we ask for it the same way and build it by hand if the chart has none
        cls.company.use_payment_pro = True
        cls.company._create_payment_bundle_journal_if_needed()
        cls.env.transaction.invalidate_ormcache()
        bundle_journal_id = cls.company._get_bundle_journal("inbound")
        if bundle_journal_id:
            cls.bundle_journal = cls.env["account.journal"].browse(bundle_journal_id)
        else:
            cls.bundle_journal = cls.env["account.journal"].create(
                {"name": "Payment Bundle FS", "type": "cash", "code": "PBUFS", "company_id": cls.company.id}
            )
            # payment_bundle is a unique mode method: a new journal does not get its line
            bundle_method = cls.env["account.payment.method"].search(
                [("code", "=", "payment_bundle"), ("payment_type", "=", "inbound")], limit=1
            )
            cls.env["account.payment.method.line"].create(
                {"payment_method_id": bundle_method.id, "journal_id": cls.bundle_journal.id}
            )
            # _get_bundle_journal is ormcached and already answered false above
            cls.env.transaction.invalidate_ormcache()
        cls.bundle_method_line = cls.bundle_journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "payment_bundle"
        )[:1]
        assert cls.bundle_method_line, "the test needs a journal with the payment_bundle method"

        cls.card_journal, cls.cash_journal = cls.env["account.journal"].create(
            [
                {"name": "Card FS", "type": "bank", "code": "CRDFS", "company_id": cls.company.id},
                {"name": "Cash FS", "type": "cash", "code": "CSHFS", "company_id": cls.company.id},
            ]
        )
        cls.card = cls.env["account.card"].create({"name": "Card FS", "company_id": cls.company.id})
        cls.plan = cls.env["account.card.installment"].create(
            {
                "card_id": cls.card.id,
                "name": "5% FS",
                "divisor": 1,
                "installment": 1,
                "surcharge_coefficient": 1.05,
            }
        )
        cls.card_method_line = cls.card_journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "manual"
        )
        cls.cash_method_line = cls.cash_journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "manual"
        )
        cls.card_method_line.available_card_ids = cls.card
        # with account_multi_store, reconcile() only accepts journals of the same store as the debt
        if "store_id" in cls.env["account.journal"]._fields:
            store = cls.company_data["default_journal_sale"].store_id
            (cls.bundle_journal | cls.card_journal | cls.cash_journal).store_id = store

    def _invoice(self, amount):
        invoice = self.init_invoice(
            "out_invoice",
            partner=self.partner_a,
            amounts=[amount],
            taxes=self.env["account.tax"],
            post=True,
        )
        return invoice

    def _bundle(self, invoice):
        """Main payment on the whole debt of the invoice, as the Pay button leaves it."""
        return self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner_a.id,
                "journal_id": self.bundle_journal.id,
                "payment_method_line_id": self.bundle_method_line.id,
                "amount": 0,
                "to_pay_move_line_ids": [
                    Command.set(invoice.line_ids.filtered(lambda line: line.display_type == "payment_term").ids)
                ],
            }
        )

    def _line(self, main, journal, method_line, card=False, plan=False):
        return self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner_a.id,
                "journal_id": journal.id,
                "payment_method_line_id": method_line.id,
                "card_id": card and card.id or False,
                "installment_id": plan and plan.id or False,
                "amount": 0,
                "main_payment_id": main.id,
            }
        )

    def test_next_line_suggests_the_debt_without_the_surcharge(self):
        """The surcharge of a line does not pay debt: the next line suggests what the invoice still owes.

        Debt 41060, first line 20000 net with 5%: 21000 charged, 1000 of surcharge. The next line has to
        suggest 21060, not 20060, which left the invoice with the surcharge unpaid (ticket 135003).
        """
        invoice = self._invoice(41060)
        main = self._bundle(invoice)
        card_line = self._line(main, self.card_journal, self.card_method_line, self.card, self.plan)
        card_line.net_amount = 20000

        with self.subTest("the card line charges the surcharge on top of its net amount"):
            self.assertAlmostEqual(card_line.amount, 21000, places=2)
            self.assertAlmostEqual(card_line.financing_surcharge, 1000, places=2)

        with self.subTest("what is left to pay is the debt minus the net amount"):
            self.assertAlmostEqual(main.payment_difference, 21060, places=2)
            self.assertAlmostEqual(card_line.payment_difference, 21060, places=2)

        with self.subTest("a line added now suggests that same amount"):
            cash_line = self._line(main, self.cash_journal, self.cash_method_line)
            self.assertAlmostEqual(cash_line.to_pay_amount, 21060, places=2)

        with self.subTest("paying it leaves the bundle with no difference"):
            cash_line.amount = 21060
            self.assertTrue(main.currency_id.is_zero(main.payment_difference))

    def test_without_surcharge_nothing_changes(self):
        """A bundle whose lines have no plan keeps subtracting the whole amount of each line."""
        invoice = self._invoice(41060)
        main = self._bundle(invoice)
        cash_line = self._line(main, self.cash_journal, self.cash_method_line)
        cash_line.amount = 20000

        self.assertAlmostEqual(cash_line.financing_surcharge, 0, places=2)
        self.assertAlmostEqual(main.payment_difference, 21060, places=2)

    def test_a_payment_without_bundle_is_untouched(self):
        """Out of a bundle the difference keeps counting the surcharge, as before this module."""
        invoice = self._invoice(41060)
        payment = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner_a.id,
                "journal_id": self.card_journal.id,
                "payment_method_line_id": self.card_method_line.id,
                "card_id": self.card.id,
                "installment_id": self.plan.id,
                "amount": 0,
                "to_pay_move_line_ids": [
                    Command.set(invoice.line_ids.filtered(lambda line: line.display_type == "payment_term").ids)
                ],
            }
        )
        payment.net_amount = 20000

        self.assertAlmostEqual(payment.financing_surcharge, 1000, places=2)
        self.assertAlmostEqual(payment.payment_difference, payment.to_pay_amount - payment.payment_total, places=2)

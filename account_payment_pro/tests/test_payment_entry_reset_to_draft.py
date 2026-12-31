# © ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestPaymentEntryResetToDraft(AccountTestInvoicingCommon):
    """Resetting the journal entry of a confirmed payment zeroed out the withholdings.

    From the entry of a receipt or a payment order the user could reset it to draft, edit an
    amount or an account and post it again: the withholdings were recomputed to zero and the
    move was balanced against the liquidity account of the journal.
    """

    def _create_posted_payment(self):
        payment = self.env["account.payment"].create(
            {
                "partner_id": self.partner_a.id,
                "payment_type": "inbound",
                "amount": 100.0,
                "journal_id": self.company_data["default_journal_bank"].id,
            }
        )
        payment.action_post()
        return payment

    def test_entry_of_confirmed_payment_cannot_be_reset(self):
        payment = self._create_posted_payment()

        with self.assertRaisesRegex(UserError, "journal entry of a payment"):
            payment.move_id.button_draft()

        self.assertEqual(payment.move_id.state, "posted", "The entry of the confirmed payment stays posted.")

    def test_resetting_the_payment_still_resets_its_entry(self):
        """The supported path: entering from the payment, which goes to draft before its entry."""
        payment = self._create_posted_payment()

        payment.action_draft()

        self.assertEqual(payment.state, "draft")
        self.assertEqual(payment.move_id.state, "draft")

    def test_entry_without_payment_can_still_be_reset(self):
        """The block only reaches the entries that come from a payment."""
        invoice = self.init_invoice("out_invoice", partner=self.partner_a, amounts=[100.0], post=True)

        invoice.button_draft()

        self.assertEqual(invoice.state, "draft")

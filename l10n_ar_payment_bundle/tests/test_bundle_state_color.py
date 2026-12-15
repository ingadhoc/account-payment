# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from lxml import etree
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestBundleStateColor(TransactionCase):
    def test_the_payments_list_colors_by_whether_the_payment_is_applied(self):
        """Behaviors:
        - Given a paid or reconciled payment, the color tells if it is applied to a debt: green if it is,
          yellow if it is not, whatever its bank match is.
        """
        view = self.env.ref("l10n_ar_payment_bundle.view_account_payment_custom_list")
        arch = self.env["account.payment"].get_view(view.id, "list")["arch"]
        state = etree.fromstring(arch).xpath("//field[@name='state']")[0]
        self.assertEqual(state.get("decoration-warning"), "state in ('paid', 'reconciled') and not is_reconciled")
        self.assertEqual(state.get("decoration-success"), "state in ('paid', 'reconciled') and is_reconciled")

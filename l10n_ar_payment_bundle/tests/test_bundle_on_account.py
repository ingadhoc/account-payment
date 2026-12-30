# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestBundleOnAccount(TransactionCase):
    """El "a cuenta" de un pago múltiple no depende de con qué pagos se calcule.

    Caso del ticket 135807: el recibo suma el unmatched_amount del principal y el de cada
    pago vinculado. El del vinculado solo quedaba en cero cuando se calculaba en el mismo
    recordset que su principal, así que el PDF que sale al confirmar mostraba el doble.
    Del mismo bloque salía el efecto inverso: un pago común calculado junto a un pago
    múltiple perdía su propio "a cuenta".
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.use_payment_pro = True

        bundle_journal_id = cls.company._get_bundle_journal("outbound")
        if bundle_journal_id:
            cls.bundle_journal = cls.env["account.journal"].browse(bundle_journal_id)
        else:
            cls.bundle_journal = cls.env["account.journal"].create(
                {
                    "name": "Payment Bundle",
                    "type": "cash",
                    "code": "PBUNO",
                    "company_id": cls.company.id,
                }
            )

        payment_method_bundle = cls.env["account.payment.method"].search([("code", "=", "payment_bundle")], limit=1)
        cls.payment_method_line = cls.env["account.payment.method.line"].search(
            [
                ("journal_id", "=", cls.bundle_journal.id),
                ("payment_method_id", "=", payment_method_bundle.id),
                ("payment_type", "=", "outbound"),
            ],
            limit=1,
        )

        cls.cash_journal = cls.env["account.journal"].create(
            {
                "name": "Caja On Account",
                "type": "cash",
                "code": "CSHOA",
                "company_id": cls.company.id,
            }
        )

        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Test Vendor On Account",
                "vat": "34278580484",
                "country_id": cls.env.ref("base.ar").id,
            }
        )

    def _create_payment(self, amount, **values):
        return self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.partner.id,
                "journal_id": self.cash_journal.id,
                "amount": amount,
                **values,
            }
        )

    def _isolated(self, payment):
        """El mismo pago en un recordset nuevo: se calcula solo, sin arrastrar a sus hermanos."""
        self.env.invalidate_all()
        return self.env["account.payment"].browse(payment.id)

    def test_on_account_does_not_depend_on_the_computed_recordset(self):
        """Un bundle de 1000 sin comprobantes imputados, y un pago común de 400 al margen."""
        main = self._create_payment(
            0.0,
            journal_id=self.bundle_journal.id,
            payment_method_line_id=self.payment_method_line.id,
        )
        linked = self._create_payment(1000.0, main_payment_id=main.id)
        plain = self._create_payment(400.0)

        main.action_post()
        plain.action_post()

        with self.subTest("el a cuenta del principal es el total del bundle"):
            self.assertAlmostEqual(self._isolated(main).unmatched_amount, 1000.0, places=2)

        with self.subTest("el pago vinculado no tiene a cuenta propio, aunque se calcule solo"):
            self.assertAlmostEqual(self._isolated(linked).unmatched_amount, 0.0, places=2)

        with self.subTest("el recibo del bundle no suma el a cuenta dos veces"):
            self.env.invalidate_all()
            self.assertAlmostEqual(sum((main | linked).mapped("unmatched_amount")), 1000.0, places=2)

        with self.subTest("un pago común calculado junto al bundle conserva su a cuenta"):
            self.env.invalidate_all()
            (main | plain).mapped("unmatched_amount")
            self.assertAlmostEqual(plain.unmatched_amount, 400.0, places=2)

        with self.subTest("el total imputado del recibo sigue siendo el total pagado"):
            self.env.invalidate_all()
            self.assertAlmostEqual(main.matched_amount + main.unmatched_amount, abs(main.payment_total), places=2)

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, common, tagged


@tagged("post_install", "-at_install")
class TestCashboxSessionAssignment(common.TransactionCase):
    """Asignación automática de cashbox_session_id en un pago (ticket 126172).

    La sesión que elige el sistema tiene que ser operable para ese pago: de la
    compañía del pago y de una caja que maneje su diario. Si no hay ninguna, el
    pago no se registra.

    Estos tests cubren el eje diario. Quedan declarados, sin test, dos escenarios:

    - El eje compañía (`company_id parent_of` y la cláusula de sucursales de
      `_get_available_domain`): no se puede demostrar en rojo aislando esa
      cláusula, nunca es la única defensa que descarta la sesión.
    - Postear un pago cuya sesión ya asignada está cerrada: hoy solo se verifica
      para la sesión destino de una transferencia interna.

    Falta la capa de invariantes (que el asiento cierre, sin líneas en cero):
    vive en AccountInvariantsMixin de account_ux y se engancha acá cuando mergee.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.journal = cls._create_journal("Cashbox Test Journal", "CBXTA")
        cls.other_journal = cls._create_journal("Cashbox Test Other Journal", "CBXTB")
        cls.income_account = cls.env["account.account"].create(
            {"name": "Cashbox Test Income", "code": "CBXTINC", "account_type": "income"}
        )
<<<<<<< d6045706ecc63744e814a7ea111f7796771315f4
        cls.partner = cls.env["res.partner"].create({"name": "Cashbox Test Partner"})
        # el usuario necesita sesión de caja en cada pago: es la config que dispara
        # la asignación automática en action_post
        cls.user = cls.env["res.users"].create(
||||||| 52dde69c4fa15c8b9e62c7457601a65074311856
        cls.journal_a = cls._create_journal("CBTA")
        cls.journal_b = cls._create_journal("CBTB")
        cls.journal_c = cls._create_journal("CBTC")
        cls.cashier = cls._create_user("cashbox_test_cashier")
        cls.other_cashier = cls._create_user("cashbox_test_other")
        cls.cashbox_a = cls._create_cashbox("Cashbox A", cls.journal_a)
        cls.cashbox_b = cls._create_cashbox("Cashbox B", cls.journal_b)
        cls.cashbox_c = cls._create_cashbox("Cashbox C", cls.journal_c)

    @classmethod
    def _create_journal(cls, code):
        journal = cls.env["account.journal"].create(
            {"name": code, "code": code, "type": "cash", "company_id": cls.company.id}
        )
        (
            journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids
        ).payment_account_id = cls.outstanding
        return journal

    @classmethod
    def _create_user(cls, login):
        return cls.env["res.users"].create(
=======
        cls.journal_a = cls._create_journal("CBTA")
        cls.journal_b = cls._create_journal("CBTB")
        cls.journal_c = cls._create_journal("CBTC")
        cls.cashier = cls._create_user("cashbox_test_cashier")
        cls.other_cashier = cls._create_user("cashbox_test_other")
        cls.invoice_user = cls._create_user("cashbox_test_invoice", group="account.group_account_invoice")
        cls.cashbox_a = cls._create_cashbox("Cashbox A", cls.journal_a)
        cls.cashbox_b = cls._create_cashbox("Cashbox B", cls.journal_b)
        cls.cashbox_c = cls._create_cashbox("Cashbox C", cls.journal_c)

    @classmethod
    def _create_journal(cls, code):
        journal = cls.env["account.journal"].create(
            {"name": code, "code": code, "type": "cash", "company_id": cls.company.id}
        )
        (
            journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids
        ).payment_account_id = cls.outstanding
        return journal

    @classmethod
    def _create_user(cls, login, group="account.group_account_user"):
        return cls.env["res.users"].create(
>>>>>>> 467505967e46425ebf844b2a8d6edecdafe5f8a4
            {
                "name": "Cashbox User",
                "login": "cashbox_user_test",
                "company_ids": [Command.set(cls.company.ids)],
                "company_id": cls.company.id,
<<<<<<< d6045706ecc63744e814a7ea111f7796771315f4
                "group_ids": [Command.link(cls.env.ref("account.group_account_user").id)],
||||||| 52dde69c4fa15c8b9e62c7457601a65074311856
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [(6, 0, cls.env.ref("account.group_account_user").ids)],
=======
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [(6, 0, cls.env.ref(group).ids)],
>>>>>>> 467505967e46425ebf844b2a8d6edecdafe5f8a4
                "requiere_account_cashbox_session": True,
            }
        )

    @classmethod
    def _create_journal(cls, name, code, company=None):
        """Diario de caja con transitoria propia.

        Sin transitoria explícita, en las bases donde la cuenta de pendientes que hereda
        el método de pago es la misma que la transitoria del diario, el diario no se
        puede crear: lo frena la constraint de account_ux.
        """
        company = company or cls.company
        suspense = cls.env["account.account"].create(
            {
                "name": "%s Suspense" % name,
                "code": "%sSUS" % code,
                "account_type": "asset_current",
                "company_ids": [Command.set(company.ids)],
            }
        )
        return cls.env["account.journal"].create(
            {
                "name": name,
                "code": code,
                "type": "cash",
                "company_id": company.id,
                "suspense_account_id": suspense.id,
            }
        )

    @classmethod
    def _create_cashbox(cls, journal, **vals):
        return cls.env["account.cashbox"].create(
            dict(
                {
                    "name": "Caja %s" % journal.code,
                    "company_id": journal.company_id.id,
                    "journal_ids": [Command.link(journal.id)],
                    "allow_concurrent_sessions": True,
                },
                **vals,
            )
        )

    @classmethod
    def _open_session(cls, journal, cashbox=None, users=None):
        """Abre una sesión de `cashbox` (o de una caja nueva que maneja `journal`).

        `users=False` deja la sesión sin restricción de usuarios (operable por cualquiera).
        """
        Session = cls.env["account.cashbox.session"]
        if not cashbox:
            cashbox = cls._create_cashbox(journal)
        session = Session.create(
            {
                "cashbox_id": cashbox.id,
                "name": "S-%s" % Session.search_count([("cashbox_id", "=", cashbox.id)]),
                "user_ids": [Command.set(cls.user.ids if users is None else [])],
            }
        )
        session.action_account_cashbox_session_open()
        return session

<<<<<<< d6045706ecc63744e814a7ea111f7796771315f4
    def _set_default_cashbox(self, cashbox):
        self.user.write({"allowed_cashbox_ids": [Command.link(cashbox.id)], "default_cashbox_id": cashbox.id})

    def _create_payment(self, journal=None):
        return (
            self.env["account.payment"]
            .with_user(self.user)
            .create(
                {
                    "journal_id": (journal or self.journal).id,
                    "partner_id": self.partner.id,
                    "amount": 100.0,
                    "date": fields.Date.today(),
                }
            )
        )

    def _post_invoice(self):
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "invoice_date": fields.Date.today(),
                "invoice_line_ids": [
                    Command.create(
                        {"name": "Cashbox test line", "account_id": self.income_account.id, "price_unit": 100.0}
                    )
                ],
            }
        )
        invoice.action_post()
        return invoice

    def _register_model(self):
        """El wizard de registro, en el contexto de una factura publicada."""
        return (
            self.env["account.payment.register"]
            .with_user(self.user)
            .with_context(active_model="account.move", active_ids=self._post_invoice().ids)
        )

    def _register_wizard(self):
        return self._register_model().create({"journal_id": self.journal.id})

    def test_single_session_of_the_payment_journal_is_assigned(self):
        """Una sola sesión candidata, de una caja que maneja el diario: se asigna."""
        session = self._open_session(self.journal)

        payment = self._create_payment()
        payment.action_post()

        self.assertEqual(payment.cashbox_session_id, session)

    def test_single_session_of_another_journal_is_not_assigned(self):
        """Una sola sesión candidata, pero de una caja que no maneja el diario del pago:
        no se asigna, y sin sesión el pago no se puede registrar."""
        self._create_cashbox(self.journal)  # gestiona el diario del pago, pero sin sesión abierta
        self._open_session(self.other_journal)

        payment = self._create_payment()

        with self.assertRaises(UserError):
            payment.action_post()
        self.assertFalse(payment.cashbox_session_id)

    def test_default_cashbox_session_of_another_journal_is_not_assigned(self):
        """Varias sesiones abiertas y caja por defecto de otro diario: no se asigna la
        sesión de la caja por defecto (era el bug: se tomaba sin validarla)."""
        self._create_cashbox(self.journal)  # gestiona el diario del pago, pero sin sesión abierta
        session = self._open_session(self.other_journal)
        self._open_session(self.other_journal, cashbox=session.cashbox_id)
        self._set_default_cashbox(session.cashbox_id)
        self.assertTrue(session.cashbox_id.current_session_id, "La caja por defecto tiene que tener sesión abierta")

        payment = self._create_payment()

        with self.assertRaises(UserError):
            payment.action_post()
        self.assertFalse(payment.cashbox_session_id)

    def test_default_cashbox_session_of_the_payment_journal_is_assigned(self):
        """Varias sesiones abiertas y caja por defecto que sí maneja el diario del pago:
        se sigue asignando su sesión actual (el caso de sesiones concurrentes no se rompe)."""
        session = self._open_session(self.journal)
        self._open_session(self.journal)
        self._set_default_cashbox(session.cashbox_id)

        payment = self._create_payment()
        payment.action_post()

        self.assertEqual(payment.cashbox_session_id, session)

    def test_journal_that_no_cashbox_manages_still_requires_a_session_and_blocks_posting(self):
        """La bandera es un espejo puro de la configuración del usuario: no se apaga porque el
        diario no tenga caja (esa distinción va solo en el mensaje del UserError). Sin caja no
        puede haber sesión posible, así que el pago queda bloqueado, no se registra sin sesión."""
        journal = self._create_journal("Cashbox Test Free Journal", "CBXTC")
        payment = self._create_payment(journal=journal)

        self.assertTrue(payment.requiere_account_cashbox_session)
        with self.assertRaisesRegex(UserError, "is not managed by any cashbox"):
            payment.action_post()
        self.assertEqual(payment.state, "draft")
        self.assertFalse(payment.cashbox_session_id)

    def test_journal_managed_by_a_cashbox_still_requires_a_session(self):
        """La contracara: si hay una caja que lo gestiona, la sesión se sigue exigiendo
        aunque no haya ninguna abierta. Si no, apagaríamos el control."""
        self._create_cashbox(self.journal)

        payment = self._create_payment()

        self.assertTrue(payment.requiere_account_cashbox_session)
        with self.assertRaisesRegex(UserError, "no open session"):
            payment.action_post()

    def test_cashbox_the_user_cannot_see_still_requires_a_session(self):
        """La caja existe pero una ir.rule se la esconde al usuario (no está entre sus
        usuarios permitidos). La sesión se sigue exigiendo: que la caja exista es
        configuración, no algo que dependa de quién mira. Sin el sudo del mensaje de
        action_post, acá el pago se hubiera registrado sin sesión creyendo que el diario no
        tiene caja."""
        other_user = self.env["res.users"].create(
            {"name": "Cashbox Other", "login": "cashbox_other_test", "company_ids": [Command.set(self.company.ids)]}
        )
        self._create_cashbox(self.journal, restrict_users=True, allowed_res_users_ids=[Command.set(other_user.ids)])

        payment = self._create_payment()

        self.assertFalse(
            self.env["account.cashbox"].with_user(self.user).search_count([("journal_ids", "=", self.journal.id)]),
            "El test necesita que la caja sea invisible para el usuario",
        )
        self.assertTrue(payment.requiere_account_cashbox_session)
        with self.assertRaisesRegex(UserError, "no open session"):
            payment.action_post()

    def test_register_wizard_does_not_assign_session_of_another_journal(self):
        """El wizard de registro escribe la sesión en los vals del pago, así que también
        tiene que descartar las sesiones de cajas que no manejan el diario."""
        self._open_session(self.other_journal)

        wizard = self._register_wizard()

        self.assertFalse(wizard.cashbox_session_id)

    def test_register_wizard_assigns_session_of_the_payment_journal(self):
        """La contracara: con la sesión abierta en una caja que sí maneja el diario del
        wizard, el pago que crea el wizard sale con esa sesión.

        La sesión va sin restricción de usuarios a propósito: `cashbox_session_id` es un
        compute almacenado, o sea `compute_sudo=True`, así que el `uid` con el que se
        evalúa el dominio no es el del usuario que registra y una sesión restringida a él
        no sería candidata. En el pago eso no se nota porque `action_post` llama al compute
        explícitamente, con el uid real.
        """
        session = self._open_session(self.journal, users=False)

        wizard = self._register_wizard()

        self.assertEqual(wizard.cashbox_session_id, session)
        payment = wizard._create_payments()
        self.assertEqual(payment.cashbox_session_id, session)

    def test_register_wizard_keeps_the_session_chosen_by_the_user(self):
        """El campo es editable en el wizard: si el usuario elige una sesión entre varias
        candidatas, el recálculo no se la puede pisar.

        Va por Form y no por write: la elección se hace en el formulario, que es donde
        corren los onchange que podrían recalcular el campo encima.
        """
        chosen = self._open_session(self.journal, users=False)
        self._open_session(self.journal, users=False)

        form = Form(self._register_model())
        form.journal_id = self.journal
        form.cashbox_session_id = chosen
        wizard = form.save()

        self.assertEqual(wizard.cashbox_session_id, chosen)
        self.assertEqual(wizard._create_payments().cashbox_session_id, chosen)

    def test_payment_session_can_be_chosen_before_the_journal(self):
        """Con un diario que ninguna caja maneja, la sesión de otra caja se sigue ofreciendo:
        al elegirla, el diario pasa a uno de esa caja. Si la lista se filtrara por diario,
        quedaría vacía y el usuario tendría que cambiar el diario primero."""
        free_journal = self._create_journal("Cashbox Test Free Journal", "CBXTE")
        session = self._open_session(self.journal)

        form = Form(self.env["account.payment"].with_user(self.user))
        form.partner_id = self.partner
        form.amount = 100.0
        form.journal_id = free_journal
        self.assertIn(session, form.available_cashbox_session_ids)
        form.cashbox_session_id = session
        self.assertEqual(form.journal_id, self.journal)
        payment = form.save()

        payment.action_post()
        self.assertEqual(payment.cashbox_session_id, session)

    def test_register_wizard_session_can_be_chosen_before_the_journal(self):
        """El mismo caso en el wizard de registro. Con dos sesiones de la misma caja, al
        ajustarse el diario el recálculo no puede pisar la que eligió el usuario."""
        free_journal = self._create_journal("Cashbox Test Free Journal", "CBXTE")
        chosen = self._open_session(self.journal, users=False)
        self._open_session(self.journal, cashbox=chosen.cashbox_id, users=False)

        form = Form(self._register_model())
        form.journal_id = free_journal
        self.assertIn(chosen, form.available_cashbox_session_ids)
        form.cashbox_session_id = chosen
        self.assertEqual(form.journal_id, self.journal)
        wizard = form.save()

        self.assertEqual(wizard.cashbox_session_id, chosen)
        self.assertEqual(wizard._create_payments().cashbox_session_id, chosen)

    def test_blank_payment_seeds_session_from_default_cashbox(self):
        """Un pago nuevo sin diario explícito (por ejemplo, creado a mano desde el formulario)
        arranca de la sesión de la caja por defecto del usuario en vez de al revés."""
        session = self._open_session(self.journal)
        self._set_default_cashbox(session.cashbox_id)

        payment = (
||||||| 52dde69c4fa15c8b9e62c7457601a65074311856
    def _post_payment(self, journal, **values):
        payment = (
=======
    def _create_payment(self, journal, **values):
        return (
>>>>>>> 467505967e46425ebf844b2a8d6edecdafe5f8a4
            self.env["account.payment"]
            .with_user(self.user)
            .create({"partner_id": self.partner.id, "amount": 100.0, "date": fields.Date.today()})
        )
<<<<<<< d6045706ecc63744e814a7ea111f7796771315f4
||||||| 52dde69c4fa15c8b9e62c7457601a65074311856
        payment.action_post()
        return payment
=======

    def _post_payment(self, journal, **values):
        payment = self._create_payment(journal, **values)
        payment.action_post()
        return payment
>>>>>>> 467505967e46425ebf844b2a8d6edecdafe5f8a4

        self.assertEqual(payment.cashbox_session_id, session)

    def test_payment_with_explicit_journal_does_not_get_seeded(self):
        """Si el caller ya fijó journal_id (wizard, transferencia, un create() directo), el
        default_get no lo pisa con la caja por defecto del usuario."""
        session = self._open_session(self.journal)
        self._set_default_cashbox(session.cashbox_id)
        self._open_session(self.other_journal)

        payment = self._create_payment(journal=self.other_journal)

        self.assertNotEqual(payment.journal_id, self.journal)

    def test_blank_payment_does_not_seed_session_from_another_company_default_cashbox(self):
        """La caja por defecto del usuario puede ser de otra compañía (multi-compañía sin
        jerarquía entre ellas, no sucursales). default_get no puede sembrar esa sesión: el
        pago se crea en la compañía activa del usuario, journal_id se resuelve ahí y nunca
        va a coincidir con la caja de la otra compañía — sin este chequeo quedaba un pago
        con sesión de una caja completamente ajena, que ningún compute posterior corrige."""
        other_company = self.env["res.company"].create({"name": "Cashbox Test Other Company"})
        self.user.write({"company_ids": [Command.link(other_company.id)]})
        other_journal = self._create_journal("Cashbox Test Other Company Journal", "CBXTD", company=other_company)
        other_session = self._open_session(other_journal)
        self._set_default_cashbox(other_session.cashbox_id)

        payment = (
            self.env["account.payment"]
            .with_user(self.user)
            .create({"partner_id": self.partner.id, "amount": 100.0, "date": fields.Date.today()})
        )
<<<<<<< d6045706ecc63744e814a7ea111f7796771315f4

        self.assertFalse(payment.cashbox_session_id)

    def _open_sessions_sharing_journals(self):
        """Dos cajas abiertas que manejan los mismos dos diarios: cada diario tiene dos
        sesiones candidatas, así que el compute por diario no puede elegir ninguna."""
        journals = self.journal | self.other_journal
        sessions = self.env["account.cashbox.session"]
        for code in ("CBXTX", "CBXTY"):
            cashbox = self._create_cashbox(self.journal, name="Caja %s" % code, journal_ids=[Command.set(journals.ids)])
            sessions |= self._open_session(self.journal, cashbox=cashbox, users=False)
        return sessions

    def test_register_wizard_keeps_the_session_when_the_journal_changes(self):
        """Con dos sesiones abiertas que comparten diarios, cambiar a otro diario de la
        sesión elegida no la borra."""
        chosen = self._open_sessions_sharing_journals()[0]

        form = Form(self._register_model())
        form.cashbox_session_id = chosen
        other = (self.journal | self.other_journal) - form.journal_id
        form.journal_id = other
        self.assertEqual(form.cashbox_session_id, chosen)
        wizard = form.save()

        payment = wizard._create_payments()
        self.assertEqual(payment.journal_id, other)
        self.assertEqual(payment.cashbox_session_id, chosen)

    def test_register_wizard_keeps_the_journal_when_the_session_is_chosen(self):
        """El caso inverso: al elegir la sesión, el diario ya elegido se mantiene si
        está en ella, aunque no sea el primero de la lista."""
        chosen = self._open_sessions_sharing_journals()[0]

        form = Form(self._register_model())
        form.cashbox_session_id = chosen
        other = (self.journal | self.other_journal) - form.journal_id
        form.cashbox_session_id = self.env["account.cashbox.session"]
        form.journal_id = other
        form.cashbox_session_id = chosen
        self.assertEqual(form.journal_id, other)
        wizard = form.save()

        payment = wizard._create_payments()
        self.assertEqual(payment.journal_id, other)
        self.assertEqual(payment.cashbox_session_id, chosen)
||||||| 52dde69c4fa15c8b9e62c7457601a65074311856
        self.assertEqual(transfer.cashbox_session_id, session_a)
        self.assertFalse(transfer.paired_internal_transfer_payment_id.cashbox_session_id)
=======
        self.assertEqual(transfer.cashbox_session_id, session_a)
        self.assertFalse(transfer.paired_internal_transfer_payment_id.cashbox_session_id)

    def test_available_journals_limited_to_session(self):
        """A payment of a session only offers the journals of that session"""
        session_a = self._open_session(self.cashbox_a, self.cashier)
        payment = self._create_payment(self.journal_a, cashbox_session_id=session_a.id)
        self.assertIn(self.journal_a, payment.available_journal_ids)
        self.assertNotIn(self.journal_b, payment.available_journal_ids)

    def test_user_outside_session_opens_payment(self):
        """An invoicing user who is not in a restricted session can still open the form of a posted
        payment of that session"""
        self._open_session(self.cashbox_a, self.cashier)
        payment = self._post_payment(self.journal_a)
        # cached session values skip record rules: drop them so the user reads from the database
        self.env.invalidate_all()
        payment_form = Form(payment.with_user(self.invoice_user))
        self.assertEqual(payment_form.journal_id, self.journal_a)

    def test_user_outside_session_cancel_on_closed_session(self):
        """An invoicing user who is not in the session gets the closed session message, not an
        access error, when cancelling a payment of a closed session"""
        session_a = self._open_session(self.cashbox_a, self.cashier)
        payment = self._post_payment(self.journal_a)
        session_a.state = "closed"
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "closed payment session"):
            payment.with_user(self.invoice_user).action_cancel()

    def test_user_outside_session_post_on_closed_session(self):
        """An invoicing user who is not in the session gets the session not open message, not an
        access error, when posting a draft payment of a closed session"""
        session_a = self._open_session(self.cashbox_a, self.cashier)
        payment = self._create_payment(self.journal_a, cashbox_session_id=session_a.id)
        session_a.state = "closed"
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "session that is not open"):
            payment.with_user(self.invoice_user).action_post()
>>>>>>> 467505967e46425ebf844b2a8d6edecdafe5f8a4

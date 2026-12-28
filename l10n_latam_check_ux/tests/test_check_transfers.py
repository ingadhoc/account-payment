from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import new_test_user, tagged


@tagged("post_install_l10n", "post_install", "-at_install")
class TestL10nLatamCheckUxTransfers(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.today()
        cls.ar = ar = cls.env.ref("base.ar")

        cls.company = cls.company_data["company"]
        cls.company_bank_journal = cls.company_data["default_journal_bank"] or cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "bank")], limit=1
        )
        cls.company_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "sale")], limit=1
        )
        third_party_checks_journals = cls.env["account.journal"].search(
            [
                ("company_id", "=", cls.company.id),
                ("inbound_payment_method_line_ids.code", "=", "in_third_party_checks"),
                ("inbound_payment_method_line_ids.code", "=", "new_third_party_checks"),
                (
                    "outbound_payment_method_line_ids.code",
                    "in",
                    ("out_third_party_checks", "return_third_party_checks"),
                ),
            ]
        )
        if len(third_party_checks_journals) < 2:
            if len(third_party_checks_journals) == 0:
                third_party_checks_journals |= cls._create_check_journal("Third Party Checks", "TPC")
            third_party_checks_journals |= cls._create_check_journal("Rejected Third Party Checks", "RTC")

        cls.third_party_check_journal = third_party_checks_journals[:1]
        cls.rejected_check_journal = third_party_checks_journals[1:2]

        cls.assertTrue(cls.company_bank_journal.ids, "A bank journal is required to run this test")
        cls.assertTrue(
            cls.third_party_check_journal.ids,
            "Third party check journal was not created so we can run the tests",
        )
        cls.assertTrue(
            cls.rejected_check_journal.ids,
            "Rejected check journal was not created so we can run the tests",
        )

        outbound_method_commands = []
        if not cls.company_bank_journal.outbound_payment_method_line_ids.filtered(
            lambda method: method.code == "own_checks"
        ):
            outbound_method_commands.append(
                Command.create(
                    {
                        "payment_method_id": cls.env.ref("l10n_latam_check.account_payment_method_own_checks").id,
                        "name": "Own Checks",
                        "payment_account_id": cls.outbound_payment_method_line.payment_account_id.id,
                    }
                )
            )
        if not cls.company_bank_journal.outbound_payment_method_line_ids.filtered(
            lambda method: method.code == "out_third_party_checks"
        ):
            outbound_method_commands.append(
                Command.create(
                    {
                        "payment_method_id": cls.env.ref(
                            "l10n_latam_check.account_payment_method_out_third_party_checks"
                        ).id,
                        "name": "Rejected Check",
                        "payment_account_id": cls.outbound_payment_method_line.payment_account_id.id,
                    }
                )
            )
        if outbound_method_commands:
            cls.company_bank_journal.write({"outbound_payment_method_line_ids": outbound_method_commands})

        if "use_payment_pro" in cls.company._fields:
            cls.company.use_payment_pro = True
        cls.eur_currency = cls.env["res.currency"].with_context(active_test=False).search([("name", "=", "EUR")])
        cls.eur_currency.active = True
        cls.partner_ri = cls.env["res.partner"].create(dict(name="RI Partner", vat="34278580484", country_id=ar.id))

    @classmethod
    def _create_check_journal(cls, name, code, company=None):
        inbound_account_id = cls.inbound_payment_method_line.payment_account_id.id
        outbound_account_id = cls.outbound_payment_method_line.payment_account_id.id
        return cls.env["account.journal"].create(
            {
                "name": name,
                "code": code,
                "type": "cash",
                "company_id": (company or cls.company).id,
                "inbound_payment_method_line_ids": [
                    Command.create(
                        {
                            "payment_method_id": cls.env.ref(
                                "l10n_latam_check.account_payment_method_new_third_party_checks"
                            ).id,
                            "name": "Receive Third Party Checks",
                            "payment_account_id": inbound_account_id,
                        }
                    ),
                    Command.create(
                        {
                            "payment_method_id": cls.env.ref(
                                "l10n_latam_check.account_payment_method_in_third_party_checks"
                            ).id,
                            "name": "Receive Existing Third Party Checks",
                            "payment_account_id": inbound_account_id,
                        }
                    ),
                ],
                "outbound_payment_method_line_ids": [
                    Command.create(
                        {
                            "payment_method_id": cls.env.ref(
                                "l10n_latam_check.account_payment_method_out_third_party_checks"
                            ).id,
                            "name": "Deliver Third Party Checks",
                            "payment_account_id": outbound_account_id,
                        }
                    )
                ],
            }
        )

    def _create_third_party_check(
        self, journal, check_number, partner=None, currency=None, payment_date=None, company=None
    ):
        payment = self.env["account.payment"].create(
            {
                "partner_id": (partner or self.partner_a).id,
                "payment_type": "inbound",
                "journal_id": journal.id,
                "company_id": (company or journal.company_id).id,
                "currency_id": (currency or journal.company_id.currency_id).id,
                "l10n_latam_new_check_ids": [
                    Command.create(
                        {
                            "name": check_number,
                            "payment_date": payment_date or fields.Date.add(fields.Date.today(), months=1),
                            "amount": 100.0,
                        }
                    )
                ],
                "payment_method_line_id": journal._get_available_payment_method_lines("inbound")
                .filtered(lambda x: x.code == "new_third_party_checks")[:1]
                .id,
            }
        )
        payment.action_post()
        return payment.l10n_latam_new_check_ids

    def _create_branch(self, name="Branch", parent=None):
        """Sucursal que comparte el plan de cuentas de su padre.

        Las propiedades company dependent del partner hay que setearlas para la sucursal
        para poder postear pagos en ella.
        """
        parent = parent or self.company
        branch = self.env["res.company"].create({"name": name, "parent_id": parent.id})
        self.partner_a.with_company(branch).write(
            {
                "property_account_receivable_id": self.company_data["default_account_receivable"].id,
                "property_account_payable_id": self.company_data["default_account_payable"].id,
            }
        )
        branch.transfer_account_id = self.company.transfer_account_id
        return branch

    def test_deposit_third_party_check_to_bank(self):
        check = self._create_third_party_check(self.third_party_check_journal, "UX-DEP-0001")
        bank_journal = self.company_bank_journal

        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
        ).create(
            {
                "to_journal_id": bank_journal.id,
            }
        )._create_payments()

        self.assertEqual(check.current_journal_id, bank_journal)

    def test_check_operations_keep_branch_company_operations(self):
        """Un cheque puede viajar entre compañías de la misma jerarquía (sucursales).

        Las operaciones de la sucursal de origen tienen que seguir visibles en el historial del
        cheque después de transferirlo a un diario de la compañía padre.
        """
        branch = self._create_branch()
        self.assertTrue(branch.transfer_account_id, "An internal transfer account is required to run this test")
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(branch_journal, "UX-BRANCH-0001")
        receipt = check.payment_id

        # the branch hands the checks over to the parent company with an internal transfer
        transfer = self.env["account.payment"].create(
            {
                "partner_id": branch.partner_id.id,
                "payment_type": "outbound",
                "is_internal_transfer": True,
                "journal_id": branch_journal.id,
                "destination_company_id": self.company.id,
                "destination_journal_id": self.third_party_check_journal.id,
                "payment_method_line_id": branch_journal._get_available_payment_method_lines("outbound")
                .filtered(lambda x: x.code == "out_third_party_checks")[:1]
                .id,
                "l10n_latam_move_check_ids": [Command.set(check.ids)],
                "amount": 100.0,
            }
        )
        transfer.action_post()

        self.assertEqual(check.current_journal_id, self.third_party_check_journal)
        # the operations of the check live in two companies of the same tree
        self.assertEqual(receipt.company_id, branch)
        self.assertEqual(transfer.paired_internal_transfer_payment_id.company_id, self.company)

        visible_operations = self.env["account.payment"].browse(check.button_open_check_operations()["domain"][0][2])
        self.assertEqual(visible_operations, receipt | check.operation_ids)

    def test_canceled_branch_transfer_returns_the_check_to_the_branch(self):
        """Cancelar la transferencia de la sucursal a la compañía padre devuelve el cheque a la
        sucursal: su diario y su compañía."""
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(branch_journal, "UX-BRANCH-0002")
        transfer = self.env["account.payment"].create(
            {
                "partner_id": branch.partner_id.id,
                "payment_type": "outbound",
                "is_internal_transfer": True,
                "journal_id": branch_journal.id,
                "destination_company_id": self.company.id,
                "destination_journal_id": self.third_party_check_journal.id,
                "payment_method_line_id": branch_journal._get_available_payment_method_lines("outbound")
                .filtered(lambda x: x.code == "out_third_party_checks")[:1]
                .id,
                "l10n_latam_move_check_ids": [Command.set(check.ids)],
                "amount": 100.0,
            }
        )
        transfer.action_post()
        with self.subTest("transferido, el cheque es de la compañía padre"):
            self.assertEqual(check.company_id, self.company)

        # the inbound leg is the last operation of the check, so the transfer is undone from there
        paired = transfer.paired_internal_transfer_payment_id
        paired.action_draft()
        paired.action_cancel()
        self.assertEqual((transfer | paired).mapped("state"), ["canceled", "canceled"])
        with self.subTest("cancelada la transferencia, vuelve a la sucursal"):
            self.assertEqual(check.current_journal_id, branch_journal)
            self.assertEqual(check.company_id, branch)

    def _mass_transfer_from_branch(self, vat=False, to_journal=None, branch=None):
        self.company.vat = "30710158254"
        branch = branch or self._create_branch()
        branch.vat = vat
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(branch_journal, f"UX-BRANCH-MT-{branch.id}")
        to_journal = to_journal or self.third_party_check_journal
        wizard = (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_context(
                active_model="l10n_latam.check",
                active_ids=check.ids,
                allowed_company_ids=(branch | self.company | to_journal.company_id).ids,
            )
            .create({"to_journal_id": to_journal.id})
        )
        return check, wizard

    def test_mass_transfer_from_branch_without_vat(self):
        """Branches are created without VAT: they transfer to their parent company anyway."""
        check, wizard = self._mass_transfer_from_branch()
        wizard._create_payments()
        self.assertEqual(check.current_journal_id, self.third_party_check_journal)
        self.assertEqual(check.company_id, self.company)

    def test_mass_transfer_in_the_branch_tree_with_another_vat(self):
        check, wizard = self._mass_transfer_from_branch(vat="30711111111")
        wizard._create_payments()
        self.assertEqual(check.current_journal_id, self.third_party_check_journal)

    def _create_branch_without_transfer_account(self):
        branch = self._create_branch(name="Branch Without Transfer Account")
        # The branch chart template is loaded in a precommit hook, which would copy the parent accounts back
        self.env.cr.precommit.run()
        branch.transfer_account_id = False
        return branch

    def test_mass_transfer_from_branch_without_its_own_transfer_account(self):
        """A branch without a transfer account uses the one of its parent, as internal transfers do."""
        branch = self._create_branch_without_transfer_account()
        check, wizard = self._mass_transfer_from_branch(branch=branch)
        outbound = wizard._create_payments()
        self.assertEqual(check.current_journal_id, self.third_party_check_journal)
        self.assertTrue(outbound._is_latam_check_transfer())

    def test_mass_transfer_to_branch_without_its_own_transfer_account(self):
        """The leg in the branch uses the transfer account of the parent and is still a check transfer."""
        branch = self._create_branch_without_transfer_account()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(self.third_party_check_journal, "UX-BRANCH-MT-TO-0001")
        wizard = (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_context(
                active_model="l10n_latam.check",
                active_ids=check.ids,
                allowed_company_ids=(self.company | branch).ids,
            )
            .create({"to_journal_id": branch_journal.id})
        )
        inbound = wizard._create_payments().paired_internal_transfer_payment_id
        self.assertEqual(inbound.company_id, branch)
        self.assertTrue(inbound._is_latam_check_transfer())
        self.assertEqual(check.current_journal_id, branch_journal)

    def test_mass_transfer_outside_the_branch_tree_is_blocked(self):
        """Another root company is another group, even with the same VAT."""
        other_company = self.setup_other_company(name="Other Group")["company"]
        other_company.vat = "30710158254"
        other_journal = self.env["account.journal"].search(
            [("company_id", "=", other_company.id), ("type", "=", "cash")], limit=1
        )
        _check, wizard = self._mass_transfer_from_branch(vat="30710158254", to_journal=other_journal)
        with self.assertRaisesRegex(ValidationError, "same branch group"):
            wizard._create_payments()

    def test_mass_transfer_creates_each_payment_in_the_company_of_its_journal(self):
        for split_payment in (False, True):
            with self.subTest(split_payment=split_payment):
                branch = self._create_branch(name=f"Branch split {split_payment}")
                check, wizard = self._mass_transfer_from_branch(branch=branch)
                wizard.split_payment = split_payment
                outbound = wizard._create_payments()
                self.assertEqual(outbound.company_id, branch)
                self.assertEqual(outbound.paired_internal_transfer_payment_id.company_id, self.company)
                self.assertEqual(check.company_id, self.company)

    def test_undo_branch_transfer_from_either_payment(self):
        """Undoing the transfer from the branch to its parent company resets both payments to draft and brings the
        check back to the branch, from the outbound payment as well as from the inbound one."""
        for leg in ("outbound", "inbound"):
            with self.subTest(leg=leg):
                branch = self._create_branch(name=f"Branch undo {leg}")
                check, wizard = self._mass_transfer_from_branch(branch=branch)
                branch_journal = check.current_journal_id
                outbound = wizard._create_payments()
                inbound = outbound.paired_internal_transfer_payment_id
                start = outbound if leg == "outbound" else inbound
                start.with_context(allowed_company_ids=(branch | self.company).ids).action_draft()
                self.assertEqual((outbound | inbound).mapped("state"), ["draft", "draft"])
                self.assertEqual(check.current_journal_id, branch_journal)
                self.assertEqual(check.company_id, branch)

    def test_undo_branch_transfer_with_one_company_active_is_blocked(self):
        branch = self._create_branch()
        check, wizard = self._mass_transfer_from_branch(branch=branch)
        outbound = wizard._create_payments()
        inbound = outbound.paired_internal_transfer_payment_id
        with self.assertRaisesRegex(UserError, "Activate"):
            inbound.with_context(allowed_company_ids=self.company.ids).action_draft()
        self.assertNotIn("draft", (outbound | inbound).mapped("state"))
        self.assertEqual(check.company_id, self.company)

        with self.subTest("a user without access to the other company is told so, not to activate it"):
            parent_user = new_test_user(
                self.env,
                login="parent_only_user_undo",
                groups="account.group_account_manager",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            self.env.invalidate_all()
            with self.assertRaisesRegex(UserError, "do not have access"):
                inbound.with_user(parent_user).with_context(allowed_company_ids=self.company.ids).action_draft()
            self.assertNotIn("draft", (outbound | inbound).mapped("state"))

    def test_mass_transfer_to_an_inactive_company_is_blocked(self):
        """With only the branch active, Odoo offers the journals of the parent company. Transferring there would leave
        the check with the company of the branch and the journal of the parent company."""
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(branch_journal, "UX-BRANCH-MT-0002")
        wizard = (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_context(active_model="l10n_latam.check", active_ids=check.ids, allowed_company_ids=branch.ids)
            .create({"to_journal_id": self.third_party_check_journal.id})
        )
        with self.assertRaisesRegex(UserError, "Activate"):
            wizard._create_payments()
        self.assertEqual(check.current_journal_id, branch_journal)

    def test_branch_user_moves_a_check_received_in_the_parent_company(self):
        """The parent company receives the check and hands it to a branch: a user of the branch only can still
        deposit it and transfer it, although the receipt is in a company the user has no access to."""
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        other_branch_journal = self._create_check_journal("Branch Third Party Checks 2", "BTP2", company=branch)
        branch_bank = self.env["account.journal"].create(
            {"name": "Branch Bank", "code": "BBNK", "type": "bank", "company_id": branch.id}
        )
        branch_user = new_test_user(
            self.env,
            login="branch_user_parent_check",
            groups="account.group_account_manager",
            company_id=branch.id,
            company_ids=[Command.set(branch.ids)],
        )
        for destination in (other_branch_journal, branch_bank):
            with self.subTest(destination=destination.name):
                check = self._create_third_party_check(self.third_party_check_journal, f"UX-PARENT-{destination.code}")
                self.env["l10n_latam.payment.mass.transfer"].with_context(
                    active_model="l10n_latam.check",
                    active_ids=check.ids,
                    allowed_company_ids=(self.company | branch).ids,
                ).create({"to_journal_id": branch_journal.id})._create_payments()
                # read from the database, as the user would: the access rules are not checked on cached values
                self.env.invalidate_all()

                self.env["l10n_latam.payment.mass.transfer"].with_user(branch_user).with_context(
                    active_model="l10n_latam.check",
                    active_ids=check.ids,
                    allowed_company_ids=branch.ids,
                ).create({"to_journal_id": destination.id})._create_payments()
                self.assertEqual(check.current_journal_id, destination)

    def test_branch_user_rejects_a_check_received_in_the_parent_company(self):
        """A user of the branch only rejects a check received in the parent company into the rejected checks journal
        of the branch, but cannot return it to the customer: the debt belongs to the company that received it."""
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        branch_rejected = self._create_check_journal("Branch Rejected Checks", "BRJC", company=branch)
        branch_rejected.l10n_latam_rejected_checks = True
        branch_user = new_test_user(
            self.env,
            login="branch_user_reject",
            groups="account.group_account_manager",
            company_id=branch.id,
            company_ids=[Command.set(branch.ids)],
        )
        check = self._create_third_party_check(self.third_party_check_journal, "UX-PARENT-REJ-0001")
        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
            allowed_company_ids=(self.company | branch).ids,
        ).create({"to_journal_id": branch_journal.id})._create_payments()
        self.env.invalidate_all()

        wizard = (
            self.env["account.check.reject.wizard"]
            .with_user(branch_user)
            .with_context(active_model="l10n_latam.check", active_ids=check.ids, allowed_company_ids=branch.ids)
            .create({"date": self.today})
        )
        self.assertFalse(wizard.return_to_customer)
        self.assertIn(self.company.name, wizard.return_blocked_message)
        self.assertNotIn("return them to the customer later", wizard.case_description)
        with self.subTest("returning it to the customer is blocked"):
            wizard.return_to_customer = True
            with self.assertRaisesRegex(UserError, "only a user of"):
                wizard.action_confirm()
        wizard.return_to_customer = False
        wizard.action_confirm()
        self.assertEqual(check.current_journal_id, branch_rejected)
        self.assertEqual(check.check_state, "rejected")

        with self.subTest("nor can the user return it afterwards"):
            self.env.invalidate_all()
            with self.assertRaisesRegex(UserError, "only a user of"):
                check.with_user(branch_user).with_context(allowed_company_ids=branch.ids).action_check_return()

    def test_branch_user_sees_the_history_of_a_check_received_in_the_parent_company(self):
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(self.third_party_check_journal, "UX-PARENT-HIST-0001")
        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
            allowed_company_ids=(self.company | branch).ids,
        ).create({"to_journal_id": branch_journal.id})._create_payments()
        branch_check = check.with_user(self._create_branch_user(branch)).with_context(allowed_company_ids=branch.ids)
        for action in ("action_view_check_operations", "_update_check_observations"):
            with self.subTest(action=action):
                self.env.invalidate_all()
                getattr(branch_check, action)()

    def test_receipt_of_a_check_in_another_company_cannot_be_undone(self):
        """With only the branch active, the receipt does not list its check: it is in the parent company."""
        branch = self._create_branch()
        check, wizard = self._mass_transfer_from_branch(branch=branch)
        receipt = check.payment_id
        wizard._create_payments()
        for action in ("action_draft", "action_cancel"):
            with self.subTest(action=action):
                self.env.invalidate_all()
                with self.assertRaisesRegex(ValidationError, "later operation"):
                    getattr(receipt.with_context(allowed_company_ids=branch.ids), action)()
                self.assertNotIn(receipt.state, ("draft", "canceled"))

    def test_mass_transfer_without_access_to_the_destination_company_is_blocked(self):
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(branch_journal, "UX-BRANCH-MT-0003")
        branch_user = new_test_user(
            self.env,
            login="branch_only_user",
            groups="account.group_account_manager",
            company_id=branch.id,
            company_ids=[Command.set(branch.ids)],
        )
        wizard = (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_user(branch_user)
            .with_context(active_model="l10n_latam.check", active_ids=check.ids, allowed_company_ids=branch.ids)
            .create({"to_journal_id": self.third_party_check_journal.id})
        )
        with self.assertRaisesRegex(UserError, "do not have access"):
            wizard._create_payments()
        self.assertEqual(check.current_journal_id, branch_journal)

    def _create_branch_user(self, branch):
        return new_test_user(
            self.env,
            login=f"branch_user_{branch.id}",
            groups="account.group_account_manager",
            company_id=branch.id,
            company_ids=[Command.set(branch.ids)],
        )

    def test_branch_user_deposits_a_check_held_in_a_shared_parent_journal(self):
        """The check of a branch held in a journal of the parent company stays in the branch when it is deposited."""
        branch = self._create_branch()
        (self.third_party_check_journal | self.company_bank_journal).shared_to_branches = "all"
        branch_user = self._create_branch_user(branch)
        for split_payment in (False, True):
            with self.subTest(split_payment=split_payment):
                branch_self = self.env(user=branch_user, context={"allowed_company_ids": branch.ids})
                check = self._create_third_party_check(
                    self.third_party_check_journal, f"UX-SHARED-{split_payment}", company=branch
                )
                self.assertEqual(check.company_id, branch)
                self.env.invalidate_all()
                wizard = (
                    branch_self["l10n_latam.payment.mass.transfer"]
                    .with_context(active_model="l10n_latam.check", active_ids=check.ids)
                    .create({"to_journal_id": self.company_bank_journal.id, "split_payment": split_payment})
                )
                # the web client saves the wizard and runs it in two requests
                self.env.invalidate_all()
                outbound = wizard._create_payments()
                self.assertEqual((outbound | outbound.paired_internal_transfer_payment_id).company_id, branch)
                self.assertEqual(check.current_journal_id, self.company_bank_journal)
                self.assertEqual(check.company_id, branch)

    def test_reject_a_branch_check_deposited_in_a_shared_parent_bank(self):
        """With both companies active, the rejection and the customer debt stay in the branch, as the check does."""
        branch = self._create_branch()
        (self.third_party_check_journal | self.company_bank_journal).shared_to_branches = "all"
        rejected_journal = self._create_check_journal("Branch Rejected Checks", "BRJC", company=branch)
        rejected_journal.l10n_latam_rejected_checks = True
        check = self._create_third_party_check(self.third_party_check_journal, "UX-SHARED-REJ", company=branch)
        context = {
            "active_model": "l10n_latam.check",
            "active_ids": check.ids,
            "allowed_company_ids": (self.company | branch).ids,
        }
        self.env["l10n_latam.payment.mass.transfer"].with_context(**context).create(
            {"to_journal_id": self.company_bank_journal.id}
        )._create_payments()
        self.env["account.check.reject.wizard"].with_context(**context).create({}).action_confirm()
        self.assertEqual(check.check_state, "returned")
        self.assertEqual(check.operation_ids.company_id, branch)

    def test_bank_rejection_receives_in_rejected_journal(self):
        check = self._create_third_party_check(self.third_party_check_journal, "UX-REJ-0001")
        bank_journal = self.company_bank_journal

        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
        ).create(
            {
                "to_journal_id": bank_journal.id,
            }
        )._create_payments()

        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
        ).create(
            {
                "to_journal_id": self.rejected_check_journal.id,
            }
        )._create_payments()

        last_operation = check._get_last_operation()
        self.assertEqual(check.current_journal_id, self.rejected_check_journal)
        self.assertEqual(last_operation.payment_type, "inbound")
        self.assertEqual(last_operation.payment_method_line_id.code, "in_third_party_checks")

        # on the operations list, the two payments of the deposit and of the rejection are named (and colored) after
        # their operation, and the receipt after its own
        operations = check._get_operations()
        rejection = last_operation | last_operation.paired_internal_transfer_payment_id
        deposit = operations.filtered("paired_internal_transfer_payment_id") - rejection
        # this rejected checks journal is not flagged as such, so the move to it reads as a transfer
        self.assertEqual(set(rejection.mapped("l10n_latam_check_operation")), {"transfer_out", "transfer_in"})
        self.assertEqual(set(deposit.mapped("l10n_latam_check_operation")), {"deposit_out", "deposit_in"})
        self.assertEqual((operations - rejection - deposit).mapped("l10n_latam_check_operation"), ["received"])

    def test_internal_transfer_own_checks_bank_to_cash(self):
        bank_journal = self.company_bank_journal
        cash_journal = self.env["account.journal"].search(
            [
                ("company_id", "=", bank_journal.company_id.id),
                ("type", "=", "cash"),
            ],
            limit=1,
        )
        self.assertTrue(cash_journal, "A cash journal is required to run this test")
        # some modules set the outstanding accounts of cash journals (saas_client_account): do not rely on them
        cash_journal.inbound_payment_method_line_ids.filtered(
            lambda line: not line.payment_account_id
        ).payment_account_id = cash_journal.default_account_id

        own_checks_method = bank_journal._get_available_payment_method_lines("outbound").filtered(
            lambda x: x.code == "own_checks"
        )[:1]
        self.assertTrue(own_checks_method, "Bank journal must have own_checks payment method")

        payment = self.env["account.payment"].create(
            {
                "partner_id": self.partner_ri.id,
                "payment_type": "outbound",
                "journal_id": bank_journal.id,
                "destination_journal_id": cash_journal.id,
                "is_internal_transfer": True,
                "payment_method_line_id": own_checks_method.id,
                "l10n_latam_new_check_ids": [
                    Command.create(
                        {
                            "payment_date": fields.Date.add(fields.Date.today(), months=1),
                            "amount": 250.0,
                        }
                    )
                ],
            }
        )
        payment.action_post()

        self.assertEqual(payment.payment_method_line_id.code, "own_checks")
        self.assertTrue(payment.paired_internal_transfer_payment_id)
        self.assertEqual(payment.paired_internal_transfer_payment_id.journal_id, cash_journal)

    def test_inbound_internal_transfer_rejects_checks_from_other_current_journal(self):
        check_on_hand = self._create_third_party_check(self.third_party_check_journal, "UX-MIX-0001")
        check_rejected = self._create_third_party_check(self.rejected_check_journal, "UX-MIX-0002")

        payment_method_in = self.rejected_check_journal._get_available_payment_method_lines("inbound").filtered(
            lambda x: x.code == "in_third_party_checks"
        )[:1]

        with self.assertRaisesRegex(ValidationError, "All selected checks must belong to the source journal"):
            self.env["account.payment"].create(
                {
                    "partner_id": self.partner_ri.id,
                    "payment_type": "inbound",
                    "is_internal_transfer": True,
                    "journal_id": self.rejected_check_journal.id,
                    "destination_journal_id": self.third_party_check_journal.id,
                    "payment_method_line_id": payment_method_in.id,
                    "l10n_latam_move_check_ids": [Command.set((check_on_hand | check_rejected).ids)],
                    "amount": 200.0,
                }
            )

    def test_reject_wizard_requires_a_journal_of_the_check_company(self):
        """Rechazar contra un diario de otra compañía migraría el cheque de compañía.

        `check_company` no lo frena porque en branches Odoo acepta registros de la compañía
        padre sobre una hija, así que la validación tiene que ser explícita.
        """
        check = self._create_third_party_check(self.third_party_check_journal, "UX-REJ-COMP-0001")
        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
        ).create({"to_journal_id": self.company_bank_journal.id})._create_payments()

        branch = self._create_branch()
        branch_rejected_journal = self._create_check_journal("Branch Rejected Checks", "BRJC", company=branch)

        wizard = (
            self.env["account.check.reject.wizard"]
            .with_context(active_model="l10n_latam.check", active_ids=check.ids)
            .create({"rejected_journal_id": branch_rejected_journal.id})
        )

        self.assertEqual(wizard.company_id, self.company)
        with self.assertRaisesRegex(UserError, "belongs to"):
            wizard.action_confirm()

    def test_reject_wizard_names_the_branch_without_a_rejected_checks_journal(self):
        """The customer debt stays in the branch, so the journal of the parent company is not offered."""
        branch = self._create_branch(name="Branch Without Rejected")
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC", company=branch)
        check = self._create_third_party_check(branch_journal, "UX-REJ-BRANCH-0001")

        wizard = (
            self.env["account.check.reject.wizard"]
            .with_context(active_model="l10n_latam.check", active_ids=check.ids)
            .create({})
        )

        self.assertTrue(wizard.missing_rejected_journal)
        self.assertFalse(wizard.rejected_journal_id)
        self.assertIn("Branch Without Rejected", wizard.missing_rejected_journal_message)
        self.assertIn(self.company.name, wizard.missing_rejected_journal_message)
        with self.assertRaisesRegex(UserError, "Branch Without Rejected"):
            wizard.action_confirm()

    # ------------------------------------------------------------------
    # third party checks on hand in the credit limit
    # ------------------------------------------------------------------
    def _set_check_credit(self, value):
        self.env["ir.config_parameter"].sudo().set_bool("l10n_latam_check_ux.add_check_credit", value)
        # the computes reading it (e.g. the credit taken of sale_exception_credit_limit) are not stored
        self.env.invalidate_all()

    def _checks_credit(self, partner=None, company=None):
        return (partner or self.partner_a)._get_on_hand_checks_credit(company or self.company)

    def test_credit_limit_warning_includes_checks_on_hand(self):
        """Checks on hand go into the credit limit warning, never into ``credit``.

        Receiving the check settles the debt in the books, so ``credit`` goes down; it is the
        accounting debt and has to match the partner ledger. The checks are added back on top of
        it only when building the warning, and only with the global setting on.
        """
        self.company.account_use_credit_limit = True
        # with sale_exception_credit_limit installed only this group can set a credit limit
        if credit_config := self.env.ref("sale_exception_credit_limit.credit_config", raise_if_not_found=False):
            self.env.user.write({"group_ids": [Command.link(credit_config.id)]})
        self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0010")
        # already due but still on hand: the money is not in the bank yet, it adds up too
        self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0011", payment_date=self.today)
        invoice = self.init_invoice("out_invoice", partner=self.partner_a, amounts=[10.0])
        partner = self.partner_a.with_company(self.company)
        credit = partner.credit
        # the invoice alone fits in the limit, the invoice plus the checks on hand do not
        partner.credit_limit = credit + invoice.amount_total + 150.0

        self._set_check_credit(False)
        invoice.invalidate_recordset(["partner_credit_warning"])
        self.assertFalse(invoice.partner_credit_warning, "Without the setting the checks are ignored")
        self.assertEqual(self._checks_credit(), 0.0)

        self._set_check_credit(True)
        invoice.invalidate_recordset(["partner_credit_warning"])
        self.assertEqual(self._checks_credit(), 200.0, "Due or not, both checks are on hand")
        self.assertIn("checks on hand", invoice.partner_credit_warning)
        partner.invalidate_recordset(["credit"])
        self.assertEqual(partner.credit, credit, "Checks never touch the accounting debt")

    def test_check_credit_leaves_out_delivered_checks(self):
        """A deposited check is not on hand anymore."""
        self._set_check_credit(True)
        check = self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0020")
        self.assertEqual(self._checks_credit(), 100.0)

        self.env["l10n_latam.payment.mass.transfer"].with_context(
            active_model="l10n_latam.check",
            active_ids=check.ids,
        ).create({"to_journal_id": self.company_bank_journal.id})._create_payments()
        self.assertEqual(check.current_journal_id, self.company_bank_journal)
        self.assertEqual(self._checks_credit(), 0.0)

    def test_check_credit_of_contacts_goes_to_commercial_partner(self):
        """The warning reads the commercial partner, so checks received from a contact add up there."""
        self._set_check_credit(True)
        contact = self.env["res.partner"].create({"name": "Contact", "parent_id": self.partner_a.id})
        self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0030", partner=contact)
        self.assertEqual(self._checks_credit(), 100.0)

    def test_check_credit_exempt_contact(self):
        """A contact flagged as exempt keeps its checks out of the credit taken; the others still add up.

        The flag is read on the commercial partner, so it also covers the checks of its contacts.
        """
        self._set_check_credit(True)
        contact = self.env["res.partner"].create({"name": "Contact", "parent_id": self.partner_a.id})
        self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0050", partner=contact)
        self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0051", partner=self.partner_b)
        self.assertEqual(self._checks_credit(), 100.0)

        self.partner_a.l10n_latam_check_credit_exempt = True
        self.assertEqual(self._checks_credit(), 0.0)
        self.assertEqual(self._checks_credit(contact), 0.0, "The contact follows its commercial partner")
        self.assertEqual(self._checks_credit(self.partner_b), 100.0, "Other partners are not affected")

    def test_check_credit_in_foreign_currency(self):
        """A check in another currency (e.g. USD checks) is converted to the company currency."""
        self._set_check_credit(True)
        self.env["res.currency.rate"].create(
            {
                "name": self.today,
                "currency_id": self.eur_currency.id,
                "company_id": self.company.id,
                "rate": 1 / 1000.0,
            }
        )
        self._create_third_party_check(self.third_party_check_journal, "UX-CREDIT-0040", currency=self.eur_currency)
        self.assertAlmostEqual(self._checks_credit(), 100_000.0)

    def test_partner_check_credit_includes_branch_checks(self):
        """El crédito por cheques tiene que abarcar el árbol de compañías, como el de core.

        `_credit_debit_get` de core agrega los apuntes con `child_of` sobre la raíz, así que
        sumar los cheques de una sola compañía deja el total inconsistente: la casa central ve
        las facturas de la sucursal pero no sus cheques.
        """
        self._set_check_credit(True)
        branch = self._create_branch()
        branch_journal = self._create_check_journal("Branch Third Party Checks", "BTPC1", company=branch)
        self._create_third_party_check(branch_journal, "UX-CREDIT-0001")

        self.assertEqual(self._checks_credit(company=self.company), 100.0)
        self.assertEqual(self._checks_credit(company=branch), 100.0)

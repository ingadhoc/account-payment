from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .mercado_pago_point_request import MercadoPagoPointRequest


class MercadoPagoPointTerminal(models.Model):
    _name = "mercado_pago.point.terminal"
    _description = "Mercado Pago Point terminal"
    _order = "name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    mp_serial = fields.Char(
        string="Terminal S/N",
        required=True,
        help="Serial number written on the back of the terminal (after S/N:).",
    )
    mp_terminal = fields.Char(
        string="Mercado Pago terminal ID",
        readonly=True,
        copy=False,
        help="Found in Mercado Pago from the serial number, e.g. NEWLAND_N950__N950NCB801293324.",
    )
    operating_mode = fields.Char(readonly=True)
    journal_id = fields.Many2one(
        "account.journal",
        required=True,
        domain="[('type', '=', 'bank')]",
        ondelete="cascade",
    )
    company_id = fields.Many2one(related="journal_id.company_id", store=True)
    mp_point_access_token = fields.Char(
        string="Production user token",
        groups="account.group_account_manager",
        copy=False,
    )
    mp_point_webhook_secret = fields.Char(
        string="Production secret key",
        groups="account.group_account_manager",
        copy=False,
    )
    mp_point_webhook_url = fields.Char(string="Mercado Pago webhook URL", compute="_compute_mp_point_webhook_url")
    user_ids = fields.Many2many(
        "res.users",
        string="Allowed users",
        help="Users that can charge with this terminal. Empty means everybody.",
    )

    def _compute_mp_point_webhook_url(self):
        for terminal in self:
            terminal.mp_point_webhook_url = f"{terminal.get_base_url()}/mercado_pago_point/notification"

    def _mp_point_client(self):
        """Only managers can see the token, but anyone who can create payments can charge with it."""
        self.ensure_one()
        if not self.env.su:
            if not self.env.user.has_group("account.group_account_invoice"):
                raise AccessError(_("You are not allowed to charge with Mercado Pago Point terminals."))
            # Record rules: only the terminals the user is allowed to charge with.
            self.check_access("read")
        return MercadoPagoPointRequest(self.sudo().mp_point_access_token)

    def _check_mp_point_manager(self):
        if not self.env.su and not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(_("Only accounting administrators can manage Mercado Pago Point terminals."))

    @api.model_create_multi
    def create(self, vals_list):
        terminals = super().create(vals_list)
        for terminal, vals in zip(terminals, vals_list, strict=True):
            if "mp_terminal" not in vals and terminal._mp_point_needs_lookup():
                terminal._mp_point_find_terminal()
        return terminals

    def write(self, vals):
        res = super().write(vals)
        if "mp_terminal" not in vals and {"mp_serial", "mp_point_access_token"} & vals.keys():
            for terminal in self.filtered(lambda t: t._mp_point_needs_lookup()):
                terminal._mp_point_find_terminal()
        return res

    def _mp_point_needs_lookup(self):
        # The demo virtual terminal is not listed by Mercado Pago: its ID is kept while it fits the serial.
        self.ensure_one()
        has_token = bool(self.sudo().mp_point_access_token)
        return has_token and not (self.mp_terminal and self.mp_serial in self.mp_terminal)

    def _mp_point_find_terminal(self):
        """Bring the terminal ID and operating mode from Mercado Pago, searching the serial number."""
        self.ensure_one()
        self._check_mp_point_manager()
        data = self._mp_point_client().call("get", "/terminals/v1/list?limit=50&offset=0").get("data", {})
        found = next((t for t in data.get("terminals") or [] if self.mp_serial in (t.get("id") or "")), None)
        if not found:
            raise UserError(_("The terminal serial number is not registered on Mercado Pago."))
        super().write({"mp_terminal": found["id"], "operating_mode": found.get("operating_mode")})

    def action_check_terminal(self):
        self.ensure_one()
        self._mp_point_find_terminal()
        return True

    def action_force_pdv(self):
        self.ensure_one()
        self._check_mp_point_manager()
        resp = self._mp_point_client().call(
            "patch",
            "/terminals/v1/setup",
            {"terminals": [{"id": self.mp_terminal, "operating_mode": "PDV"}]},
        )
        terminals = resp.get("terminals") or []
        if not terminals or terminals[0].get("operating_mode") != "PDV":
            raise UserError(_("Unexpected Mercado Pago response: %s", resp))
        self.operating_mode = "PDV"
        return True

    def action_simulate_pending_payment(self):
        """Test credentials only: Mercado Pago marks the pending order of the terminal as paid."""
        self.ensure_one()
        self._check_mp_point_manager()
        payment = self.env["account.payment"].search(
            [("mp_terminal_id", "=", self.id), ("state", "=", "draft"), ("mp_order", "!=", False)],
            limit=1,
            order="id desc",
        )
        if not payment:
            raise UserError(_("The terminal has no payment waiting for Mercado Pago."))
        self._mp_point_client().call(
            "post",
            f"/v1/orders/{payment.mp_order}/events",
            {
                "status": "processed",
                "payment_method_type": "credit_card",
                "installments": 1,
                "payment_method_id": "visa",
            },
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": _(
                    "Order %s marked as paid. In a few seconds, click Check in the payment window.", payment.mp_order
                ),
            },
        }

    @api.model
    def _create_demo_data(self):
        """Bank journal with the Point payment method and Mercado Pago's virtual test terminal."""
        company = self.env.company
        if not company.chart_template:
            return
        Journal = self.env["account.journal"]
        journal = Journal.search([("code", "=", "MPPT"), ("company_id", "=", company.id)], limit=1)
        if not journal:
            journal = Journal.create(
                {"name": "Mercado Pago Point (demo)", "type": "bank", "code": "MPPT", "company_id": company.id}
            )
        method = self.env.ref("account_payment_mercado_pago_point.account_payment_method_mp_point_in")
        if method not in journal.inbound_payment_method_line_ids.payment_method_id:
            journal.inbound_payment_method_line_ids = [
                fields.Command.create({"payment_method_id": method.id, "name": "Mercado Pago Point"})
            ]
        if journal.mp_point_terminal_ids:
            return
        self.create(
            {
                "name": "Virtual terminal (test)",
                "mp_serial": "SBX0000001",
                "mp_terminal": "NEWLAND_N950__SBX0000001",
                "journal_id": journal.id,
            }
        )

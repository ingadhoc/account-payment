import hashlib
import hmac
import logging
import re

from odoo import SUPERUSER_ID, http
from odoo.exceptions import UserError
from odoo.http import request

_logger = logging.getLogger(__name__)


class MercadoPagoPointWebhook(http.Controller):
    @http.route("/mercado_pago_point/notification", methods=["POST"], type="http", auth="public", csrf=False)
    def notification(self, **kwargs):
        x_request_id = request.httprequest.headers.get("X-Request-Id")
        x_signature = request.httprequest.headers.get("X-Signature") or ""
        ts_m = re.search(r"ts=(\d+)", x_signature)
        v1_m = re.search(r"v1=([a-f0-9]+)", x_signature)
        data = request.httprequest.get_json(silent=True)
        order_id = (
            data.get("data", {}).get("id") if isinstance(data, dict) and isinstance(data.get("data"), dict) else None
        )
        if not x_request_id or not ts_m or not v1_m or data.get("type") != "order" or not isinstance(order_id, str):
            _logger.warning("Mercado Pago Point: malformed notification")
            return http.Response(status=400)

        payment = request.env["account.payment"].sudo().search([("mp_order", "=", order_id)], limit=1)
        if not payment:
            # Not ours: acknowledge so Mercado Pago stops retrying.
            return http.Response("OK", status=200)

        secret = payment.mp_terminal_id.mp_point_webhook_secret
        if not secret:
            _logger.error("Mercado Pago Point: terminal %s has no webhook secret", payment.mp_terminal_id.id)
            return http.Response(status=401)
        # Mercado Pago signs the data.id query param lowercased.
        signed = f"id:{kwargs.get('data.id', '').lower()};request-id:{x_request_id};ts:{ts_m.group(1)};"
        expected = hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, v1_m.group(1)):
            _logger.error("Mercado Pago Point: bad signature for order %s", order_id)
            return http.Response(status=401)

        # Free the payment if the order ended without being charged, even with no wait window open.
        # A processed order is posted from the user's session, by the wait window.
        if payment.state == "draft":
            try:
                payment.with_user(SUPERUSER_ID)._mp_point_sync_order()
            except UserError as error:
                _logger.warning("Mercado Pago Point: cannot sync order %s: %s", order_id, error)
        # Whoever has this payment's wait window open is subscribed to its channel.
        request.env["bus.bus"].sudo()._sendone(
            f"mp_point_payment_{payment.id}", "mp_point_wait_check", {"payment_id": payment.id}
        )
        return http.Response("OK", status=200)

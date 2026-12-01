import logging
import uuid

import requests
from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

MP_API_URL = "https://api.mercadopago.com"
REQUEST_TIMEOUT = 10


class MercadoPagoPointRequest:
    """Thin client for the Mercado Pago Orders and Terminals APIs."""

    def __init__(self, access_token):
        if not access_token:
            raise UserError(_("The terminal has no Mercado Pago access token."))
        self.access_token = access_token

    def call(self, method, endpoint, payload=None, idempotent=False, headers=None):
        all_headers = {"Authorization": f"Bearer {self.access_token}"}
        if idempotent:
            all_headers["X-Idempotency-Key"] = str(uuid.uuid4())
        all_headers.update(headers or {})
        try:
            response = requests.request(
                method,
                MP_API_URL + endpoint,
                headers=all_headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )
        except requests.exceptions.RequestException as error:
            _logger.warning("Cannot connect with Mercado Pago: %s", error)
            raise UserError(_("Cannot connect with Mercado Pago: %s", error)) from error
        if response.status_code == 204 or not response.content:
            return {}
        try:
            data = response.json()
        except ValueError as error:
            raise UserError(_("Cannot decode Mercado Pago response: %s", response.text)) from error
        if response.status_code >= 400:
            _logger.warning("Mercado Pago error %s on %s: %s", response.status_code, endpoint, data)
            errors = data.get("errors") if isinstance(data, dict) else None
            detail = (
                "; ".join(f"{e.get('code')}: {e.get('message')}" if isinstance(e, dict) else str(e) for e in errors)
                if isinstance(errors, list)
                else str(data)
            )
            raise UserError(
                _("Mercado Pago returned an error (%(code)s): %(detail)s", code=response.status_code, detail=detail)
            )
        return data

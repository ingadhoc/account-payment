import re
from urllib.parse import urlsplit

from odoo import _
from odoo.addons.payment.controllers.portal import PaymentPortal
from odoo.exceptions import AccessError, MissingError, ValidationError
from odoo.http import request, route
from odoo.tools import format_amount, format_date

# Model of the document each payment route pays.
DOCUMENT_ROUTES = {
    r"/invoice/transaction/(\d+)": "account.move",
    r"/my/orders/(\d+)/transaction": "sale.order",
}


class PaymentPortalSimilar(PaymentPortal):
    # `website` makes the message follow the language of the portal.
    @route("/payment/similar_transaction", type="jsonrpc", auth="public", website=True)
    def payment_similar_transaction(self, transaction_route, amount, access_token=None):
        """Return the warning to show before paying a document again, or False.

        :param str transaction_route: The route that will create the transaction; it tells the document
        :param float amount: The amount to pay
        :param str access_token: The token of the document, the same one its transaction route checks
        """
        # The route of an order carries its access token in the query.
        path = urlsplit(transaction_route or "").path
        for pattern, model in DOCUMENT_ROUTES.items():
            match = re.fullmatch(pattern, path)
            if match and model in request.env:
                break
        else:
            return False
        try:
            document_sudo = self._document_check_access(model, int(match[1]), access_token)
        except (AccessError, MissingError):
            raise ValidationError(_("The access token is invalid."))

        similar = request.env["payment.transaction"].sudo()._get_similar_transactions(document_sudo, float(amount))
        if not similar:
            return False
        values = {
            "amount": format_amount(request.env, similar[0].amount, similar[0].currency_id),
            "date": format_date(request.env, similar[0].create_date),
        }
        if similar[0].state == "done":
            return _("You already made a payment of %(amount)s on %(date)s. Do you want to pay again?", **values)
        return _(
            "There is already a payment of %(amount)s from %(date)s in process, and it can take a few days to be "
            "confirmed. Do you want to pay again?",
            **values,
        )

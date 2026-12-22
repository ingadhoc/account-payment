import logging
import re

from psycopg2.extras import Json

_logger = logging.getLogger(__name__)

# Amount expressions that a payment receipt template may still carry:
# - the one this module wrote until 19.0.3.6.0: payment_total is in the debt currency, so a payment in another
#   currency showed the debt amount with the payment currency symbol;
# - the one the 18.0 fix wrote (bases upgraded from 18.0): it compares against the company currency, so a payment in
#   company currency of a debt in another currency showed the debt amount with the company currency symbol.
OLD_AMOUNTS = [
    re.compile(r"format_amount\(\s*object\.payment_total\s*,\s*object\.currency_id\s*\)"),
    re.compile(
        r"format_amount\(\s*object\.payment_total\s*,\s*object\.company_id\.currency_id\s*\)"
        r"(?:\s|&#10;)+if(?:\s|&#10;)+object\.company_id\.currency_id\s*==\s*object\.currency_id"
        r"(?:\s|&#10;)+else(?:\s|&#10;)+format_amount\(\s*object\.amount\s*,\s*object\.currency_id\s*\)"
    ),
]
NEW_AMOUNT = (
    "(format_amount(object.payment_total, object.destination_currency_id) "
    "if object.currency_id == object.destination_currency_id "
    "else format_amount(object.amount, object.currency_id))"
)


def _fix_amount(body):
    for old in OLD_AMOUNTS:
        body = old.sub(NEW_AMOUNT, body)
    return body


def migrate(cr, version):
    """Fix the receipt amount only, in every language, so templates edited by the customer keep their text."""
    cr.execute(
        "SELECT id, body_html FROM mail_template WHERE model = 'account.payment' AND body_html::text LIKE %s",
        ["%object.payment_total%"],
    )
    for template_id, body_html in cr.fetchall():
        fixed = {lang: _fix_amount(body) if body else body for lang, body in body_html.items()}
        if fixed == body_html:
            continue
        cr.execute("UPDATE mail_template SET body_html = %s WHERE id = %s", [Json(fixed), template_id])
        _logger.info("Payment receipt amount fixed in mail template %s", template_id)

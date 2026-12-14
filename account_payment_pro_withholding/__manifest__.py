# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
{
    "name": "Account Payment Pro Withholding",
    "version": "20.0.1.0.0",
    "category": "Payment",
    "website": "www.adhoc.com.ar",
    "author": "ADHOC SA",
    "license": "AGPL-3",
    "external_dependencies": {
        "python": [],
        "bin": [],
    },
    "depends": [
        "account_payment_pro",
        "l10n_account_withholding_tax",
    ],
    "data": [
        "views/account_payment_view.xml",
    ],
    "installable": True,
    "auto_install": True,
    "application": False,
    "demo": [],
}

{
    "name": "Mercado Pago Point on Payments",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Send the payment amount to a Mercado Pago Point terminal and post it when the terminal confirms",
    "author": "ADHOC SA",
    "website": "https://www.adhoc.inc",
    "license": "AGPL-3",
    "depends": ["account", "bus"],
    "data": [
        "security/ir.model.access.csv",
        "security/mercado_pago_point_security.xml",
        "data/account_payment_method_data.xml",
        "views/mercado_pago_point_terminal_views.xml",
        "views/account_payment_views.xml",
        "wizards/mercado_pago_point_wait_views.xml",
        "wizards/account_payment_register_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "account_payment_mercado_pago_point/static/src/js/mp_point_wait_form.js",
        ],
    },
    "demo": [
        "demo/mercado_pago_point_demo.xml",
    ],
    "installable": True,
    "auto_install": False,
}

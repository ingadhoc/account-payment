{
    "name": "payment retry",
    "author": "ADHOC SA",
    "website": "https://www.adhoc.inc",
    "category": "Payment",
    "version": "19.0.1.3.0",
    "depends": ["account_payment_ux"],
    "license": "LGPL-3",
    "images": [],
    "installable": True,
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "wizards/payment_transaction_retry.xml",
        "wizards/electronic_payment_pending_confirm.xml",
    ],
}

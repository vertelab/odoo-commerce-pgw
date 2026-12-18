{
    "name": "POS Revolut Accounting",
    "summary": "Book Revolut terminal fees and payouts in Odoo 18",
    "version": "18.0.1.0.0",
    "category": "Sales/Point of Sale",
    "license": "LGPL-3",
    "author": "Vertel",
    "depends": ["pos_revolut", "payment", "account"],
    "data": [
        "security/ir.model.access.csv",
        "views/pos_payment_method_views.xml",
    ],
    "installable": True,
}

# -*- coding: utf-8 -*-
##############################################################################
#
# OpenERP, Open Source Management Solution, third party addon
# Copyright (C) 2004-2015 Vertel Sverige AB (<http://vertel.se>).
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
#
##############################################################################
{
    'name': 'Payson Payment Acquirer',
    'version': '1.0',
    'summary': 'Payment Acquirer: Payson Implementation',
    'category': 'Accounting/Payment Acquirers',
    'description': """
    Payson Payment Acquirer
    """,
    'author': 'Vertel Sverige AB',
    'license': 'AGPL-3',
    'images': ['static/description/banner.png'], # 560x280 px.
    'website': 'https://vertel.se/apps/odoo-commerce-pgw/payment_payson',
    'depends': ['payment','stock'],
    'data': [
        'views/payson.xml',
        'views/payment_acquirer.xml',
        'views/stock_picking_view.xml',
        'views/templates.xml',
        'data/payson.xml',
    ],
    'installable': True,
}

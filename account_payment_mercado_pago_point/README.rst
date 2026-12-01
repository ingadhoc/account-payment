.. |company| replace:: ADHOC SA

.. |company_logo| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-logo.png
   :alt: ADHOC SA
   :target: https://www.adhoc.com.ar

.. |icon| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-icon.png

.. image:: https://img.shields.io/badge/license-AGPL--3-blue.png
   :target: https://www.gnu.org/licenses/agpl
   :alt: License: AGPL-3

==============================
Mercado Pago Point on Payments
==============================

Charge a customer payment on a Mercado Pago Point terminal from the backend, without Point of Sale.
When the payment is confirmed, the amount is sent to the terminal (Mercado Pago Orders API) and the
payment stays in draft, linked to its invoices, until Mercado Pago confirms the order. Then it is posted
and reconciled with the invoices.

A wait window shows the order status while the customer pays. It can be closed: the order is kept on the
payment and the window is opened again with **Check terminal**. The Mercado Pago webhook only wakes up
the open window, which checks the order in the user's session.

Installation
============

To install this module, you need to:

#. Only need to install the module

Configuration
=============

To configure this module, you need to:

#. In Mercado Pago, with the customer's account:

   * Create a Point application, selecting **in-person payments** (own integration, not the platform
     one), and copy its production access token (``APP_USR-...``).
   * In the application webhooks, set the webhook URL shown in the Odoo terminal
     (``/mercado_pago_point/notification``), subscribe it to **Order** events and copy the secret key.
   * Create a store and a point of sale, and link the terminal to it (one terminal per point of sale).
     The terminals then show up in the Mercado Pago dashboard.

#. Go to Accounting > Configuration > Accounting > Mercado Pago Point terminals and create a terminal:
   **Terminal S/N** (written on the back of the terminal), bank journal and, optionally, the users
   allowed to charge with it. Field names follow Odoo's ``pos_mercado_pago``.
#. In the terminal, fill the **Production user token** and the **Production secret key** (webhook)
   (only accounting administrators see them). Users who can create payments charge with the terminal
   without seeing the token.
#. With the token, the Mercado Pago terminal ID is found from the serial number. **Check in Mercado
   Pago** searches it again and brings the operating mode.
#. Use **Force PDV** if the terminal is not in PDV mode yet. The STANDALONE mode is not supported.
#. In the bank journal, add the **Mercado Pago Point** payment method to the incoming payments.

In Chile, Mercado Pago only supports the Point Smart 2 terminal.

For tests, Mercado Pago provides a virtual terminal (``NEWLAND_N950__SBX0000001``, created by the demo data,
as Mercado Pago does not list it) and the terminal action
**Simulate payment (test)** marks its pending order as paid (test credentials only).

Usage
=====

To use this module, you need to:

#. Register a payment of a customer invoice with the **Mercado Pago Point** method and a terminal. The
   terminal enabled for the user is proposed.
#. The amount is sent to the terminal, the payment stays in draft and the wait window opens. When the
   customer pays, the window closes by itself (webhook) or with **Check**, and the payment is posted and
   reconciled. The Mercado Pago order and payment are kept on the payment, and the payment ID (the one of
   the Mercado Pago account statement) is added to the memo, so each charge matches its own statement line.
#. If the window is closed, **Check terminal** on the draft payment opens it again. The order expires
   after 15 minutes; a canceled, expired or failed order can be sent again with **Retry**, and a pending
   one canceled with **Cancel order**.

Known limitations:

* No refunds: refund from Mercado Pago and register it manually in Odoo.
* One payment at a time, only from invoice payments (not from sale orders).
* The payment difference cannot be written off.
* In PDV mode the terminal only charges what Odoo sends. If Odoo or the connection fails during a charge,
  cancel it on the terminal; charges made in STANDALONE (manual) mode are not synchronized with Odoo.

.. image:: https://odoo-community.org/website/image/ir.attachment/5784_f2813bd/datas
   :alt: Try me on Runbot
   :target: http://runbot.adhoc.com.ar/

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/ingadhoc/account-payment/issues>`_. In case of trouble, please
check there if your issue has already been reported. If you spotted it first,
help us smashing it by providing a detailed and welcomed feedback.

Credits
=======

Images
------

* |company| |icon|

Contributors
------------

Maintainer
----------

|company_logo|

This module is maintained by the |company|.

To contribute to this module, please visit https://www.adhoc.com.ar.

import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { patch } from "@web/core/utils/patch";

import { PaymentForm } from "@payment/interactions/payment_form";

patch(PaymentForm.prototype, {
    /**
     * Ask for confirmation, before creating the transaction, if the payment looks repeated.
     *
     * @override
     */
    async _initiatePaymentFlow() {
        const message = await this.waitFor(this._getSimilarTransactionWarning());
        if (message) {
            this._enableButton(); // The blocked UI would cover the dialog.
            if (!(await this.waitFor(this._confirmSimilarTransaction(message)))) {
                return;
            }
            this._disableButton(true);
        }
        return super._initiatePaymentFlow(...arguments);
    },

    /**
     * @private
     * @return {Promise<string|false>}
     */
    async _getSimilarTransactionWarning() {
        const amount = parseFloat(this.paymentContext.amount);
        if (!amount || this.paymentContext.mode === "validation") {
            return false;
        }
        try {
            return await rpc("/payment/similar_transaction", {
                transaction_route: this.paymentContext.transactionRoute,
                amount,
                access_token: this.paymentContext.accessToken,
            });
        } catch (error) {
            // A failed check must not prevent the customer from paying.
            console.warn("Could not check for similar payments", error);
            return false;
        }
    },

    /**
     * @private
     * @param {string} message
     * @return {Promise<boolean>} Whether the customer wants to pay anyway.
     */
    _confirmSimilarTransaction(message) {
        return new Promise((resolve) => {
            this.services.dialog.add(
                ConfirmationDialog,
                {
                    title: _t("Similar payment found"),
                    body: message,
                    confirmLabel: _t("Pay anyway"),
                    confirm: () => resolve(true),
                    cancel: () => resolve(false),
                },
                { onClose: () => resolve(false) }
            );
        });
    },
});

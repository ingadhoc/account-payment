# Account Payment Pro Breakdown

## Description

Lets the user decide how much of a payment goes to each selected debt, when the payment settles only part of them. Without it, Odoo spreads the payment by due date and the user cannot choose.

Payments that do not use the breakdown behave as before.

## Main Features

### Column in the Debts Tab
- **Break Down Amount**: on a draft payment with selected debts, the button next to **Remove All** shows the **Amount to Allocate** column in the same list of debts, at zero. **Remove Breakdown** hides it and clears the amounts, without touching the selected debts.
- **Fixed amount**: the payment amount is not edited nor recalculated: it is only broken down. When the amounts do not add up to it, the tab shows the difference. The payment can be saved like that, but not posted.
- **Debts at zero**: they are left untouched. When no debt has an amount, the payment is matched by due date, as without the breakdown.
- **Changing the debts**: adding debts keeps the amounts already typed, and removing one takes its amount with it. **Remove All** also removes the breakdown.
- **Credit notes**: they do not take an amount. They are reconciled with what is left open.
- **Currency**: the amounts are in the debt currency of the payment. When the company reconciles in its own currency, what each debt receives is measured in that currency, at the rate of the payment.
- **Posted payments**: the column stays in the **Paid** tab, read-only.

### Journal Entry
- **One counterpart line per debt**: the counterpart of the entry is split by the breakdown. The liquidity lines do not change, so a payment with several checks works the same.
- **Reconciliation**: on posting, each part is reconciled with its own debt and what was not allocated stays open. Debts in another currency keep the rate of the payment for each part, and the exchange difference is booked per debt.
- **Back to draft**: the entry follows the breakdown again on the next posting, and editing the payment in draft keeps the parts while they still add up.

### Posting Checks
A payment with a breakdown cannot be posted when the amounts do not add up to the payment, a debt of the breakdown is no longer selected, or a debt receives more than it owes now.

## Known Limits

- **Multiple payments** (`l10n_ar_payment_bundle`): they cannot be broken down. The button is hidden, and a payment turned into a multiple one after breaking it down cannot be posted until the breakdown is removed.
- **Early payment discount** (`account_payment_early_discount`): a payment that applies the discount cannot be broken down, because the discount spreads the payment by due date. Click **Exclude** on the discount to break it down.

## Usage

1. Create a customer receipt or a supplier payment and select the debts.
2. Click **Break Down Amount** and type the amount for each debt.
3. Confirm the payment.

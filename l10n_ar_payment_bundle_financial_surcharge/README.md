# Argentinean Payment Bundle Financial Surcharge

## Description

Technical bridge module between **Argentinean Payment bundle** and **Account Payment Financial Surcharge**. On a payment bundle, the financial surcharge of a line is not paying the selected debt, so it does not count against what is left to pay.

It is installed automatically when both modules are installed.

## Main Features

### What is Left to Pay
- **Difference**: the difference of the bundle counts the net amount of each line, not its total. The surcharge is invoiced to the customer when the payment is posted, so while the bundle is built it is neither debt nor payment of debt.
- **Suggested amount**: a line added after one with surcharge suggests the debt that is still unpaid. Without this module it suggested that amount minus the surcharge, the payment looked balanced, and the invoice was left with the surcharge unpaid.
- **Refunds**: the surcharge of a line that goes in the opposite direction of the main payment is subtracted, as its total is.

### Without Surcharge
- A bundle whose lines have no card plan behaves exactly as without this module.

## Usage

1. Create and post a customer invoice.
2. Register a payment from the invoice and select the **Multiple payments** journal.
3. Add a linked payment with a card and a financing plan, and load its net amount.
4. Add the next linked payment: the suggested amount is the debt that is still unpaid, with no surcharge subtracted.
5. Post the main payment. The surcharge is invoiced and the invoice is left with no balance.

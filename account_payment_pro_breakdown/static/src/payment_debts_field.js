import { registry } from "@web/core/registry";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";
import { ListRenderer } from "@web/views/list/list_renderer";

export class PaymentDebtsListRenderer extends ListRenderer {
    /** Leaving the last debt ends the edition, instead of opening the dialog to add another one. */
    onCellKeydownEditMode(hotkey, cell, group, record) {
        const { list } = this.props;
        if (["tab", "enter"].includes(hotkey) && record === list.records.at(-1)) {
            list.leaveEditMode();
            return true;
        }
        return super.onCellKeydownEditMode(...arguments);
    }
}

export class PaymentDebtsField extends X2ManyField {
    static components = { ...X2ManyField.components, ListRenderer: PaymentDebtsListRenderer };
}

registry.category("fields").add("payment_debts", {
    ...x2ManyField,
    component: PaymentDebtsField,
});

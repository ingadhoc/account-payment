import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

import { Component, t, useProps } from "@odoo/owl";

/**
 * Clickable icon for a list column (a button column has no header). With the boolean set it shows the history
 * icon and opens the operations of the check through button_open_check_operations. With the boolean unset and a
 * remove_method option it shows the trash icon of the rows whose can_remove is set, and calls that method.
 */
export class LaterOperationButtonField extends Component {
    static template = "l10n_latam_check_ux.LaterOperationButtonField";

    props = useProps({ ...standardFieldProps, removeMethod: t.string().optional() });

    setup() {
        this.action = useService("action");
    }

    get canRemove() {
        return Boolean(this.props.removeMethod && this.props.record.data.can_remove);
    }

    async call(method) {
        const { record } = this.props;
        if (!record.resId) {
            return;
        }
        await record.save();
        // the same path as a button of type object: the server completes the action it returns
        await this.action.doActionButton({
            type: "object",
            name: method,
            resModel: record.resModel,
            resId: record.resId,
            resIds: [record.resId],
            context: record.context,
        });
    }

    openOperations() {
        return this.call("button_open_check_operations");
    }

    removeCheck() {
        return this.call(this.props.removeMethod);
    }
}

export const laterOperationButtonField = {
    component: LaterOperationButtonField,
    displayName: _t("Operations button"),
    supportedTypes: ["boolean"],
    extractProps: ({ options }) => ({ removeMethod: options.remove_method }),
};

registry.category("fields").add("later_operation_button", laterOperationButtonField);

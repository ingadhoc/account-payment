import { registry } from "@web/core/registry";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";
import { executeButtonCallback } from "@web/views/view_button/view_button_hook";

// the hold only applies to what the user does in this form: every load resets the context
export class HoldTheLineModel extends formView.Model {
    _getNextConfig(currentConfig, params) {
        const config = super._getNextConfig(currentConfig, params);
        config.context.htl_hold_amount = true;
        return config;
    }
}

export class HoldTheLineFormController extends FormController {
    async create() {
        const dirty = await this.model.root.isDirty();
        const onError = (error, options) => this.onSaveError(error, options, true);
        const canProceed = !dirty || (await this.model.root.save({ onError }));
        if (canProceed) {
            await executeButtonCallback(this.ui.activeElement, async () => {
                const action = await this.orm.call(this.model.root.resModel, "action_htl_new_payment", [[]], {
                    context: this.props.context,
                });
                const resIds = [...this.model.root.resIds, action.res_id];
                await this.model.load({ resId: action.res_id, resIds });
            });
        }
    }
}

registry.category("views").add("htl_payment_form", {
    ...formView,
    Controller: HoldTheLineFormController,
    Model: HoldTheLineModel,
});

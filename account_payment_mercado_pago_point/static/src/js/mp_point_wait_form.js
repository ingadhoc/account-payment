import { onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";

export class MpPointWaitFormController extends FormController {
    setup() {
        super.setup();
        this.actionService = useService("action");
        this.busService = useService("bus_service");
        this.notification = useService("notification");
        this.mounted = false;
        this.checking = false;
        // The webhook only wakes the window up: it runs "Check" like the button does.
        const onWebhook = async ({ payment_id }) => {
            if (!this.mounted || this.checking || payment_id !== this.paymentId) {
                return;
            }
            this.checking = true;
            try {
                const action = await this.orm.call("mercado_pago.point.wait", "action_check", [[this.model.root.resId]]);
                if (!this.mounted) {
                    return;
                }
                if (action.res_model === "account.payment") {
                    await this.actionService.doAction(action);
                } else {
                    await this.model.root.load();
                }
            } catch (error) {
                if (this.mounted) {
                    this.notification.add(error.data?.message || error.message || String(error), { type: "danger" });
                }
            } finally {
                this.checking = false;
            }
        };
        onMounted(() => {
            this.mounted = true;
            this.paymentId = this.model.root.data.payment_id?.id;
            this.channel = `mp_point_payment_${this.paymentId}`;
            this.busService.addChannel(this.channel);
            this.busService.subscribe("mp_point_wait_check", onWebhook);
        });
        onWillUnmount(() => {
            this.mounted = false;
            this.busService.unsubscribe("mp_point_wait_check", onWebhook);
            this.busService.deleteChannel(this.channel);
        });
    }
}

registry.category("views").add("mp_point_wait_form", {
    ...formView,
    Controller: MpPointWaitFormController,
});

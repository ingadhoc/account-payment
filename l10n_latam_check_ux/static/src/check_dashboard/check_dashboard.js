import { registry } from "@web/core/registry";
import { ORM } from "@web/core/orm_plugin";
import { formatMonetary } from "@web/views/fields/formatters";
import { listView } from "@web/views/list/list_view";
import { ListRenderer } from "@web/views/list/list_renderer";
import { useService } from "@web/core/utils/hooks";

import { Component, onWillStart, proxy, t, usePlugin, useProps } from "@odoo/owl";

/**
 * KPI cards shown on top of a checks list: one per check state, with count and amount, plus the checks due
 * this week. A click applies the filters of the card on the list, replacing the current search.
 */
export class CheckDashboard extends Component {
    static template = "l10n_latam_check_ux.CheckDashboard";

    props = useProps({ section: t.string(), domain: t.array().optional() });
    orm = usePlugin(ORM);

    setup() {
        this.action = useService("action");
        this.state = proxy({ cards: [] });
        onWillStart(async () => {
            this.state.cards = await this.orm.call("l10n_latam.check", "get_check_dashboard_data", [
                this.props.section,
                this.props.domain,
            ]);
        });
    }

    formatAmount(amount) {
        return formatMonetary(amount.amount, { currencyId: amount.currency_id });
    }

    async openWarning(card) {
        const action = await this.orm.call("l10n_latam.check", "action_open_rejected_checks_journals", [
            card.warning_company_ids,
        ]);
        await this.action.doAction(action);
    }

    applyCard(card) {
        const searchModel = this.env.searchModel;
        const items = searchModel.getSearchItems((item) => card.filters.includes(item.name));
        searchModel.query.length = 0;
        for (const item of items) {
            searchModel.toggleSearchItem(item.id);
        }
    }
}

export class ThirdPartyCheckListRenderer extends ListRenderer {
    static template = "l10n_latam_check_ux.CheckListRenderer";
    static components = { ...ListRenderer.components, CheckDashboard };

    get checkDashboardSection() {
        return "third_party";
    }

    /** In a dialog the cards count only the checks it lists, not every check of the section. */
    get checkDashboardDomain() {
        return this.env.inDialog ? this.env.searchModel.globalDomain : undefined;
    }
}

export class OwnCheckListRenderer extends ThirdPartyCheckListRenderer {
    get checkDashboardSection() {
        // the dialog to add third party checks to a payment opens this list, the default one of the model
        return this.props.list.context.check_dashboard_section || "own";
    }
}

registry.category("views").add("l10n_latam_third_party_check_list", {
    ...listView,
    Renderer: ThirdPartyCheckListRenderer,
});
registry.category("views").add("l10n_latam_own_check_list", {
    ...listView,
    Renderer: OwnCheckListRenderer,
});

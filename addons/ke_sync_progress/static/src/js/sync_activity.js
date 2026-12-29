/** @odoo-module **/
import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// Ogni quanto si rileggono le attività (millisecondi).
const REFRESH_MS = 5000;

export class KeSyncActivity extends Component {
    static template = "ke_sync_progress.SyncActivity";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            active: [], recent: [], recent_hours: 6, updated: "", loaded: false, error: "",
        });
        onWillStart(() => this.load());
        onMounted(() => {
            this.timer = setInterval(() => this.load(), REFRESH_MS);
        });
        onWillUnmount(() => clearInterval(this.timer));
    }

    async load() {
        if (this.loading) {
            return;
        }
        this.loading = true;
        try {
            const data = await this.orm.silent.call("ke.sync.activity", "get_activities", []);
            Object.assign(this.state, data, { loaded: true, error: "" });
        } catch {
            // Server in riavvio o rete assente: si riprova al giro dopo, senza finestre di errore.
            this.state.error = "Aggiornamento non riuscito, riprovo tra poco.";
        } finally {
            this.loading = false;
        }
    }

    barClass(row) {
        if (row.stale) {
            return "bg-warning";
        }
        return row.state === "queued" ? "bg-secondary" : "bg-primary";
    }

    stateClass(row) {
        return {
            running: "text-bg-primary",
            queued: "text-bg-secondary",
            done: "text-bg-success",
            error: "text-bg-danger",
            cancelled: "text-bg-warning",
        }[row.state] || "text-bg-light";
    }

    open(row) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: row.model,
            res_id: row.id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("ke_sync_progress.activity", KeSyncActivity);

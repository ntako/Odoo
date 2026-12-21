/** @odoo-module **/
// Campo "Codice" di Arrivo merce (2026-12-21): Invio (lo mandano anche i lettori) o la fotocamera del telefono
// chiamano action_scan. Le letture si mettono in coda, così un lettore veloce non ne perde.

import { Component, onMounted, useRef, useState } from "@odoo/owl";
import * as BarcodeScanner from "@web/core/barcode/barcode_dialog";
import { isBarcodeScannerSupported } from "@web/core/barcode/barcode_video_scanner";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

export class ScanCodeField extends Component {
    static template = "ke_stock_lookup.ScanCodeField";
    static props = { ...standardFieldProps, placeholder: { type: String, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.input = useRef("input");
        this.state = useState({ busy: false });
        this.queue = [];
        this.canScan = isBarcodeScannerSupported();
        onMounted(() => this.focus());
    }

    /** Sul telefono niente fuoco automatico: aprirebbe la tastiera a ogni lettura. */
    focus() {
        if (this.input.el && !this.env.isSmall) {
            this.input.el.focus();
        }
    }

    onKeydown(ev) {
        if (ev.key === "Enter" || (ev.key === "Tab" && ev.target.value)) {
            ev.preventDefault();
            ev.stopPropagation();
            const code = ev.target.value.trim();
            ev.target.value = "";
            this.add(code);
        }
    }

    async onCamera() {
        const code = await BarcodeScanner.scanBarcode(this.env);
        if (code) {
            this.add(code);
        }
    }

    async add(code) {
        if (!code) {
            return;
        }
        this.queue.push(code);
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        const record = this.props.record;
        try {
            if (!(await record.save())) {
                this.queue = [];
                return;
            }
            while (this.queue.length) {
                const ok = await this.orm.call(record.resModel, "action_scan", [
                    [record.resId],
                    this.queue.shift(),
                ]);
                if (!ok && navigator.vibrate) {
                    navigator.vibrate(300);
                }
            }
        } catch (error) {
            this.queue = [];
            throw error;
        } finally {
            this.state.busy = false;
            if (record.resId) {
                await record.load();
            }
            this.focus();
        }
    }
}

registry.category("fields").add("ke_scan_code", {
    component: ScanCodeField,
    supportedTypes: ["char"],
    extractProps: ({ placeholder }) => ({ placeholder }),
});

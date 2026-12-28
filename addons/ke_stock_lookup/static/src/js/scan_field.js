/** @odoo-module **/
// Campo "Codice" di Arrivo merce (2026-12-21): Invio (lo mandano anche i lettori) o la fotocamera del telefono
// chiamano action_scan. Le letture si mettono in coda, così un lettore veloce non ne perde.
// 2026-12-22: un suono (e la vibrazione sul telefono) per ogni esito, così si legge senza guardare lo schermo;
// si può togliere con l'altoparlante, e la scelta resta su quel telefono o computer.

import { Component, onMounted, useRef, useState } from "@odoo/owl";
import * as BarcodeScanner from "@web/core/barcode/barcode_dialog";
import { isBarcodeScannerSupported } from "@web/core/barcode/barcode_video_scanner";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

// Note per esito di action_scan: [frequenza Hz (0 = pausa), durata s]. Vibrazione in ms.
const TONES = {
    ok: [[1400, 0.09]],
    times: [[1000, 0.05], [0, 0.03], [1000, 0.05]],
    warn: [[440, 0.18], [0, 0.07], [440, 0.18], [0, 0.07], [440, 0.18]],
    ask: [[700, 0.12], [0, 0.05], [500, 0.25]],
};
const VIBRATE = { warn: [250, 100, 250, 100, 250], ask: [300] };
const MUTE_KEY = "ke_stock_lookup.scan_mute";

export class ScanCodeField extends Component {
    static template = "ke_stock_lookup.ScanCodeField";
    static props = {
        ...standardFieldProps,
        placeholder: { type: String, optional: true },
        times: { type: Array, optional: true },
        readAs: { type: Boolean, optional: true },
    };
    static defaultProps = { times: [], readAs: false };
    // "Leggo" (2026-12-28): pezzo o confezione detto prima, per tutte le letture (campo read_as della schermata).
    static READ_AS = [
        ["ask", "Chiedi", "Pezzo o confezione? lo chiede a ogni lettura"],
        ["piece", "Pezzi", "L'EAN del pezzo conta sempre 1 pezzo"],
        ["pack", "Confezioni", "L'EAN del pezzo conta sempre la confezione"],
    ];

    setup() {
        this.orm = useService("orm");
        this.input = useRef("input");
        this.state = useState({ busy: false, mute: localStorage.getItem(MUTE_KEY) === "1" });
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

    /** Moltiplicatore della prossima lettura (campo scan_times della schermata, se c'è). */
    get currentTimes() {
        return this.props.record.data.scan_times || 1;
    }

    get readAsChoices() {
        return ScanCodeField.READ_AS;
    }

    get currentReadAs() {
        return this.props.record.data.read_as || "ask";
    }

    /** Pulsante "Leggo": si salva con la lettura seguente; il fuoco torna al campo per il lettore. */
    async setReadAs(value) {
        await this.props.record.update({ read_as: value });
        this.focus();
    }

    /** Pulsante ×N: come scrivere "Nx" (resta per tutte le letture); sullo stesso già attivo, "1x" lo toglie. */
    setTimes(n) {
        this.add(this.currentTimes === n ? "1x" : `${n}x`);
    }

    toggleMute() {
        this.state.mute = !this.state.mute;
        localStorage.setItem(MUTE_KEY, this.state.mute ? "1" : "0");
        if (!this.state.mute) {
            this.signal("ok");
        }
        this.focus();
    }

    /** Suono e vibrazione per un esito. Il suono parte solo dopo un tasto o un tocco: lo vuole il browser. */
    signal(kind) {
        if (VIBRATE[kind] && navigator.vibrate) {
            navigator.vibrate(VIBRATE[kind]);
        }
        if (this.state.mute) {
            return;
        }
        try {
            const Audio = window.AudioContext || window.webkitAudioContext;
            this.audio ||= new Audio();
            if (this.audio.state === "suspended") {
                this.audio.resume();
            }
            let at = this.audio.currentTime + 0.01;
            for (const [freq, length] of TONES[kind] || TONES.ask) {
                if (freq) {
                    const osc = this.audio.createOscillator();
                    const gain = this.audio.createGain();
                    osc.type = "square";
                    osc.frequency.value = freq;
                    gain.gain.setValueAtTime(0.15, at);
                    gain.gain.exponentialRampToValueAtTime(0.001, at + length);
                    osc.connect(gain).connect(this.audio.destination);
                    osc.start(at);
                    osc.stop(at + length);
                }
                at += length;
            }
        } catch {
            // Niente audio su questo browser: restano il messaggio e la vibrazione.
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
                const result = await this.orm.call(record.resModel, "action_scan", [
                    [record.resId],
                    this.queue.shift(),
                ]);
                this.signal(result);
            }
        } catch (error) {
            this.queue = [];
            this.signal("warn");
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
    // options="{'times': [2, 3, 5, 10]}": pulsanti dei moltiplicatori (solo dove action_scan capisce "5x").
    // options="{'read_as': true}": pulsanti "Leggo: Chiedi / Pezzi / Confezioni" (campo read_as nella schermata).
    extractProps: ({ placeholder, options }) => ({
        placeholder,
        times: options.times || [],
        readAs: Boolean(options.read_as),
    }),
});

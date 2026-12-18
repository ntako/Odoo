/** @odoo-module **/
// Cerca merce (2026-12-18, chiesto dall'utente): dal telefono le ubicazioni si modificano in una
// finestra, e il suo "Salva e chiudi" di Odoo riporta solo i valori nella schermata. Qui, chiusa la
// finestra, parte anche il "Salva" della schermata (action_save), che scrive davvero la giacenza.

import { registry } from "@web/core/registry";
import { useOpenX2ManyRecord, useX2ManyCrud } from "@web/views/fields/relational_utils";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";

export class StockLookupLinesField extends X2ManyField {
    setup() {
        super.setup();
        const { saveRecord, updateRecord } = useX2ManyCrud(() => this.list, false);
        let saved = false;
        const thenSave = (apply) => async (record) => {
            await apply(record);
            saved = true;
        };
        const openRecord = useOpenX2ManyRecord({
            resModel: this.list.resModel,
            activeField: this.activeField,
            activeActions: this.activeActions,
            getList: () => this.list,
            saveRecord: thenSave(saveRecord),
            updateRecord: thenSave(updateRecord),
            isMany2Many: false,
        });
        this._openRecord = (params) =>
            openRecord({
                ...params,
                controls: this.controls,
                // Con "Annulla" o la X non si salva nulla.
                onClose: () => {
                    if (saved) {
                        saved = false;
                        this.saveLookup();
                    }
                },
            });
    }

    /** Come premere "Salva" nella schermata: salva il modulo e chiama action_save. */
    saveLookup() {
        const record = this.props.record;
        return this.env.onClickViewButton({
            clickParams: { name: "action_save", type: "object" },
            getResParams: () => ({
                resModel: record.resModel,
                resId: record.resId,
                resIds: record.resIds,
                context: record.context,
                evalContext: record.evalContext,
            }),
        });
    }
}

registry.category("fields").add("ke_stock_lookup_lines", {
    ...x2ManyField,
    component: StockLookupLinesField,
    supportedTypes: ["one2many"],
});

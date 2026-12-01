/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PartnerDetailsEdit } from "@point_of_sale/app/screens/partner_list/partner_editor/partner_editor";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";

// R-05 / UC-13: checkbox persetujuan di editor pelanggan POS; server tetap menolak bila tidak dicentang.
patch(PartnerDetailsEdit.prototype, {
    setup() {
        super.setup(...arguments);
        const partner = this.props.partner;
        this.changes.ub_persetujuan_data = partner.ub_persetujuan_data || false;
        this.changes.ub_persetujuan_promosi = partner.ub_persetujuan_promosi || false;
    },
    saveChanges() {
        if (!this.props.partner.id && !this.changes.ub_persetujuan_data) {
            return this.popup.add(ErrorPopup, {
                title: _t("Persetujuan data wajib"),
                body: _t("Pelanggan harus menyetujui pemrosesan data pribadi sebelum didaftarkan."),
            });
        }
        return super.saveChanges(...arguments);
    },
});

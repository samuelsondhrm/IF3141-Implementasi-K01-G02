/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { Component } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { TextInputPopup } from "@point_of_sale/app/utils/input_popups/text_input_popup";

// G3 / UC-11 langkah 13: harga/diskon di luar aturan wajib beralasan; server menolak tanpa alasan dan mencatatnya
// di Audit Harga. Tanpa pos_hr tidak ada PIN Manajer: Manajer sendiri yang mengubah harga dari akunnya.
export class AlasanHargaButton extends Component {
    static template = "unlimited_billiard.AlasanHargaButton";

    setup() {
        this.pos = usePos();
    }
    async click() {
        const order = this.pos.get_order();
        const line = order?.get_selected_orderline();
        if (!line) {
            await this.pos.popup.add(ErrorPopup, {
                title: _t("Belum ada butir dipilih"),
                body: _t("Pilih butir yang harganya diubah terlebih dahulu."),
            });
            return;
        }
        const { confirmed, payload } = await this.pos.popup.add(TextInputPopup, {
            title: _t("Alasan Ubah Harga: %s", line.get_full_product_name()),
            startingValue: line.ub_alasan_harga || "",
            placeholder: _t("mis. kompensasi keluhan pelanggan"),
        });
        if (confirmed) {
            line.ub_alasan_harga = payload.trim();
            order.save_to_db();
        }
    }
}

// Odoo hanya menonaktifkan Price untuk kasir tanpa hak ubah harga; % Disc ikut dinonaktifkan agar diskon Admin tidak
// sempat tampil terpasang lalu baru ditolak server saat disimpan/dibayar.
patch(ProductScreen.prototype, {
    getNumpadButtons() {
        const buttons = super.getNumpadButtons();
        const disc = buttons.find((b) => b.value === "discount");
        disc.disabled ||= !this.pos.cashierHasPriceControlRights();
        return buttons;
    },
});

ProductScreen.addControlButton({
    component: AlasanHargaButton,
    condition: function () {
        return this.pos.cashierHasPriceControlRights();
    },
});

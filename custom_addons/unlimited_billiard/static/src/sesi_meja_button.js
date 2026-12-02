/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { Component, useState, onWillStart, onWillUnmount } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { SelectionPopup } from "@point_of_sale/app/utils/input_popups/selection_popup";
import { NumberPopup } from "@point_of_sale/app/utils/input_popups/number_popup";
import { ConfirmPopup } from "@point_of_sale/app/utils/confirm_popup/confirm_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";

// FR-08: tombol Mulai Sesi / Selesai Sesi pada layar pesanan meja (L-08/L-09).
export class SesiMejaButton extends Component {
    static template = "unlimited_billiard.SesiMejaButton";

    setup() {
        this.pos = usePos();
        this.popup = useService("popup");
        // ORM tanpa proteksi komponen: refresh/aksi yang masih berjalan saat layar ditinggalkan tidak memunculkan "Component is destroyed".
        this.orm = this.env.services.orm;
        this.state = useState({ sesi: false, busy: false });
        onWillStart(() => this.refresh());
        const timer = setInterval(() => this.refresh(), 30000);
        onWillUnmount(() => clearInterval(timer));
    }

    get order() {
        return this.pos.get_order();
    }

    get label() {
        const sesi = this.state.sesi;
        if (!sesi) {
            return _t("Mulai Sesi");
        }
        const biaya = this.env.utils.formatCurrency(sesi.biaya_sewa);
        if (sesi.status === "selesai") {
            return _t("Tagihkan Sewa · %s", biaya);
        }
        return _t("Selesai Sesi · %s mnt · %s", sesi.durasi_menit, biaya);
    }

    async refresh() {
        const order = this.order;
        if (!order?.tableId) {
            return;
        }
        let sesi = await this.orm.call("ub.sesi.meja", "pos_status", [order.name, order.tableId]);
        if (sesi && sesi.status === "selesai" && this.sudahDitagih(sesi.id)) {
            sesi = false; // baris sewa sudah ada di pesanan ini, tinggal disinkronkan
        }
        this.state.sesi = sesi;
        const aktif = sesi && sesi.status !== "selesai" ? sesi : undefined;
        this.pos.ubSesiMeja = { ...this.pos.ubSesiMeja, [order.tableId]: aktif };
    }

    async click() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            await this.refresh();
            await (this.state.sesi ? this.selesai() : this.mulai());
        } catch (error) {
            const body = error?.data?.message || error?.message || String(error);
            await this.popup.add(ErrorPopup, { title: _t("Sesi Meja"), body });
        } finally {
            this.state.busy = false;
        }
    }

    async mulai() {
        const { confirmed, payload: jenis } = await this.popup.add(SelectionPopup, {
            title: _t("Mulai sesi %s", this.order.getTable()?.name || ""),
            list: [
                { id: 1, label: _t("Open Table (dihitung per menit)"), item: "open_table", isSelected: true },
                { id: 2, label: _t("Durasi Tetap (paket jam)"), item: "durasi_tetap" },
            ],
        });
        if (!confirmed) {
            return;
        }
        let durasi = 0;
        if (jenis === "durasi_tetap") {
            const res = await this.popup.add(NumberPopup, { title: _t("Durasi dipesan (jam)"), startingValue: 1 });
            if (!res.confirmed) {
                return;
            }
            durasi = parseFloat(res.payload) || 0;
        }
        this.state.sesi = await this.orm.call("ub.sesi.meja", "pos_mulai", [], {
            meja_id: this.order.tableId,
            pos_reference: this.order.name,
            partner_id: this.order.get_partner()?.id || false,
            jenis_tarif: jenis,
            durasi_dipesan: durasi,
        });
        // Sesi yatim (pesanan lama ditinggalkan tanpa butir) diikutkan server ke pesanan ini; pulihkan pelanggannya.
        const partner = !this.order.get_partner() && this.pos.db.get_partner_by_id(this.state.sesi.partner_id);
        if (partner) {
            this.order.set_partner(partner);
        }
        this.pos.ubSesiMeja = { ...this.pos.ubSesiMeja, [this.order.tableId]: this.state.sesi };
    }

    sudahDitagih(sesiId) {
        return this.order.get_orderlines().some((line) => line.ub_sesi_meja_id === sesiId);
    }

    // UC-09 langkah 8: rincian per periode tarif (data segar dari refresh() di click) sebelum Admin mengonfirmasi.
    rincianTeks(sesi) {
        const rp = (nilai) => this.env.utils.formatCurrency(nilai);
        const periode = (sesi.rincian || []).map(
            (r) => `${r.mulai}–${r.selesai} · ${r.tarif} (${rp(r.tarif_per_jam)}/jam) · ${r.menit} mnt · ${rp(r.biaya)}`
        );
        return [
            _t("Rincian periode tarif:"),
            ...periode,
            _t("Durasi aktual %s menit, ditagihkan %s menit.", sesi.durasi_menit, sesi.menit_ditagih),
            _t("Total biaya sewa %s.", rp(sesi.biaya_sewa)),
            _t("Biaya final dihitung pada menit konfirmasi; baris Sewa Meja akan ditambahkan ke pesanan."),
        ].join("\n");
    }

    async selesai() {
        const sesi = this.state.sesi;
        const { confirmed } = sesi.status === "selesai" ? { confirmed: true } : await this.popup.add(ConfirmPopup, {
            title: _t("Selesai sesi meja?"),
            body: this.rincianTeks(sesi),
        });
        if (!confirmed) {
            return;
        }
        const hasil = await this.orm.call("ub.sesi.meja", "pos_selesai", [[sesi.id]], {
            meja_id: this.order.tableId,
            pos_reference: this.order.name,
            partner_id: this.order.get_partner()?.id || false,
        });
        // pos_selesai idempoten: bila koneksi putus setelah sesi ditutup, klik ulang menagih tanpa menutup lagi.
        if (!this.sudahDitagih(hasil.id)) {
            const product = this.pos.db.get_product_by_id(hasil.product_id);
            const line = await this.order.add_product(product, { quantity: 1, price: hasil.biaya_sewa, merge: false });
            if (line) {
                line.price_type = "manual"; // jangan dihitung ulang oleh pricelist
                line.ub_sesi_meja_id = hasil.id;
                line.set_customer_note(hasil.keterangan); // rincian segmen tarif tercetak di setruk
            }
        }
        this.state.sesi = false;
        this.pos.ubSesiMeja = { ...this.pos.ubSesiMeja, [this.order.tableId]: undefined };
    }
}

ProductScreen.addControlButton({
    component: SesiMejaButton,
    condition: function () {
        return this.pos.config.module_pos_restaurant;
    },
    position: ["before", "SetPricelistButton"],
});

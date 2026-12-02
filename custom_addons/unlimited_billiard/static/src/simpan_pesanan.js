/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { Component } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { renderToElement } from "@web/core/utils/render";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { Order, Orderline } from "@point_of_sale/app/store/models";
import { HWPrinter } from "@point_of_sale/app/printer/hw_printer";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";

// R-02 / FR-03: "Simpan Pesanan" menyimpan butir ke server dan memotong bahan dalam satu transaksi.
// Sukses hanya ditampilkan setelah server menjawab; saat luring pesanan TIDAK dianggap tersimpan.
patch(PosStore.prototype, {
    async ubSimpanPesanan(order, { diam = false } = {}) {
        if (!order || order.finalized) {
            return true;
        }
        // Pesanan yang pernah tersimpan boleh disimpan kosong: semua butirnya dibatalkan (bahan kembali, tiket batal).
        if (!order.get_orderlines().length && !order.server_id) {
            this.popup.add(ErrorPopup, { title: _t("Pesanan kosong"), body: _t("Tambahkan menu terlebih dahulu.") });
            return false;
        }
        try {
            const hasil = await this.orm.call("pos.order", "ub_simpan_pesanan", [order.export_as_JSON()]);
            order.server_id = hasil.id;
            if (!diam) {
                this.env.services.pos_notification.add(_t("Pesanan tersimpan di server · stok bahan diperbarui"), 3000);
            }
            return hasil;
        } catch (error) {
            const pesan = error?.data?.message || error?.message || "";
            await this.popup.add(ErrorPopup, {
                title: _t("Pesanan belum tersimpan"),
                body: _t(
                    "Pesanan belum tersimpan di server sehingga stok bahan BELUM dipotong dan tiket tidak dikirim. " +
                        "Periksa koneksi lalu coba lagi. %s",
                    pesan
                ),
            });
            return false;
        }
    },
    // Tombol Order: simpan dulu (stok terpotong), baru kirim tiket. Bila tiket gagal, perubahan tidak ditandai
    // terkirim sehingga Order bisa ditekan ulang; stok aman karena sinkron stok berbasis selisih.
    async sendOrderInPreparationUpdateLastChange(order, cancelled = false) {
        if (!(await this.ubSimpanPesanan(order, { diam: true }))) {
            return;
        }
        if (this.printers_category_ids_set.size) {
            const changes = order.changesToOrder(cancelled);
            if (changes.cancelled.length > 0 || changes.new.length > 0) {
                let terkirim = false;
                try {
                    terkirim = await order.printChanges(cancelled);
                } catch (error) {
                    console.warn("Tiket Kitchen gagal dikirim", error);
                }
                if (!terkirim) {
                    await this.popup.add(ErrorPopup, {
                        title: _t("Tiket Kitchen belum terkirim"),
                        body: _t("Pesanan sudah tersimpan, tetapi tiket belum sampai ke Kitchen. Tekan Order lagi untuk mengirim ulang."),
                    });
                    return;
                }
            }
        }
        order.updateLastOrderChange();
        order.save_to_db();
        this.ordersToUpdateSet.add(order);
        await this.sendDraftToServer();
    },
});

patch(Order.prototype, {
    _ubPerubahan(cancelled) {
        // Sama dengan changesToOrder(), ditambah uuid baris agar tiket tertaut ke butir pesanan.
        const hasil = [];
        if (cancelled) {
            for (const c of Object.values(this.lastOrderPrepaChange)) {
                hasil.push({ ...c, jenis: "batal", quantity: Math.abs(c.quantity) });
            }
            return hasil;
        }
        for (const [kunci, c] of Object.entries(this.getOrderChanges().orderlines)) {
            const line_uuid = kunci.split(" - ")[0];
            hasil.push({ ...c, line_uuid, jenis: c.quantity > 0 ? "baru" : "batal", quantity: Math.abs(c.quantity) });
        }
        return hasil;
    },
    async printChanges(cancelled) {
        const semua = this._ubPerubahan(cancelled);
        const d = new Date();
        const time = { hours: String(d.getHours()).padStart(2, "0"), minutes: String(d.getMinutes()).padStart(2, "0") };
        let berhasil = true;
        for (const printer of this.pos.unwatched.printers) {
            const kategori = printer.config.product_categories_ids;
            const perubahan = semua.filter((c) => this.pos.db.is_product_in_category(kategori, c.product_id));
            if (!perubahan.length) {
                continue;
            }
            const meja = this.pos.config.module_pos_restaurant ? this.getTable()?.name : false;
            const tiket = await this.pos.orm.call("ub.tiket.kitchen", "pos_buat_tiket", [
                this.name,
                printer.config.id,
                perubahan,
                meja || false,
            ]);
            const receipt = renderToElement("point_of_sale.OrderChangeReceipt", {
                changes: {
                    new: perubahan.filter((c) => c.jenis === "baru"),
                    cancelled: perubahan.filter((c) => c.jenis === "batal"),
                    table_name: meja,
                    floor_name: this.pos.config.module_pos_restaurant ? this.getTable()?.floor?.name : false,
                    name: this.name || "unknown order",
                    time,
                    ub_tiket: tiket.name,
                },
            });
            printer.ubTiketId = tiket.id;
            let result;
            try {
                result = await printer.printReceipt(receipt);
            } finally {
                printer.ubTiketId = false;
            }
            if (!result.successful) {
                berhasil = false;
                await this.pos.orm.call("ub.tiket.kitchen", "pos_tandai_gagal", [tiket.id]);
            }
        }
        return berhasil;
    },
});

patch(HWPrinter.prototype, {
    sendPrintingJob(img) {
        return this.sendAction({ action: "print_receipt", receipt: img, ub_tiket_id: this.ubTiketId || false });
    },
});

// R-08: baris Sewa Meja membawa id sesinya supaya server dapat menolak tagihan ganda/tanpa sesi.
// G3: alasan perubahan harga Manajer ikut terkirim (tidak dicetak di setruk).
patch(Orderline.prototype, {
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.ub_sesi_meja_id = json.ub_sesi_meja_id || false;
        this.ub_alasan_harga = json.ub_alasan_harga || "";
    },
    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        json.ub_sesi_meja_id = this.ub_sesi_meja_id || false;
        json.ub_alasan_harga = this.ub_alasan_harga || "";
        return json;
    },
    can_be_merged_with(orderline) {
        return !this.ub_sesi_meja_id && !orderline.ub_sesi_meja_id && super.can_be_merged_with(...arguments);
    },
});

export class SimpanPesananButton extends Component {
    static template = "unlimited_billiard.SimpanPesananButton";

    setup() {
        this.pos = usePos();
        this.state = { busy: false };
        this.notification = useService("pos_notification");
    }
    async click() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            await this.pos.ubSimpanPesanan(this.pos.get_order());
        } finally {
            this.state.busy = false;
        }
    }
}

ProductScreen.addControlButton({
    component: SimpanPesananButton,
    condition: () => true,
    position: ["before", "SesiMejaButton"],
});

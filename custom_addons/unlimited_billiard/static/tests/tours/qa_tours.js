/** @odoo-module */

import { registry } from "@web/core/registry";
import * as FloorScreen from "@pos_restaurant/../tests/tours/helpers/FloorScreenTourMethods";
import * as ProductScreen from "@point_of_sale/../tests/tours/helpers/ProductScreenTourMethods";
import * as TextInputPopup from "@point_of_sale/../tests/tours/helpers/TextInputPopupTourMethods";
import * as PaymentScreen from "@point_of_sale/../tests/tours/helpers/PaymentScreenTourMethods";
import * as ReceiptScreen from "@point_of_sale/../tests/tours/helpers/ReceiptScreenTourMethods";

// Langkah QA manual Handoff 04 yang kini dijalankan otomatis oleh tests/test_ui_qa.py (Chrome headless).
const tours = registry.category("web_tour.tours");
const tersimpan = { trigger: ".o_form_status_indicator_buttons.invisible", isCheck: true };

// G1 / TC-OPN-04: kolom Dihitung, peringatan jumlah belum dihitung, lalu Tandai Semua Dihitung lewat dialog konfirmasi.
tours.add("ub_qa_opname_dihitung", {
    test: true,
    steps: () => [
        { trigger: ".o_form_view .alert-warning:contains('belum ditandai Dihitung')", isCheck: true },
        { trigger: ".o_field_one2many[name=line_ids] th:contains('Dihitung')", isCheck: true },
        { trigger: "button[name=action_tandai_semua_dihitung]" },
        { trigger: ".modal-footer .btn-primary" },
        { trigger: ".o_form_view:not(:has(button[name=action_tandai_semua_dihitung])):not(:has(.alert-warning))", isCheck: true },
    ],
});

// G5 / TC-SHF-03: penerima mengisi catatan penerima saat serah terima menunggu konfirmasi.
tours.add("ub_qa_catatan_penerima_diisi", {
    test: true,
    steps: () => [
        { trigger: ".o_field_widget[name=catatan_penerima] textarea", run: "text Stok ayam sudah saya cek ulang" },
        { trigger: ".o_form_button_save" },
        tersimpan,
    ],
});

// G5: selain penerima, kolom catatan penerima hanya tampil (readonly).
tours.add("ub_qa_catatan_penerima_readonly", {
    test: true,
    steps: () => [
        { trigger: ".o_field_widget[name=catatan]:has(textarea)", isCheck: true },
        {
            // Field readonly yang kosong tidak berukuran (tak dianggap terlihat oleh tour), jadi dicek lewat form.
            trigger: ".o_form_view .o_field_widget[name=catatan]",
            run() {
                const el = document.querySelector(".o_field_widget[name=catatan_penerima]");
                if (el.querySelector("textarea, input") || !el.classList.contains("o_readonly_modifier")) {
                    throw new Error(`Catatan penerima masih bisa diisi: ${el.outerHTML}`);
                }
            },
        },
    ],
});

// G2 / TC-PRICE-04: Manajer mengubah jam berlaku Early Time dari form pricelist.
tours.add("ub_qa_aturan_sewa_form", {
    test: true,
    steps: () => [
        { trigger: ".o_form_view .o_horizontal_separator:contains('Aturan Sewa Meja')", isCheck: true },
        { trigger: ".o_field_widget[name=ub_jam_mulai] input", run: "text 11:00" },
        { trigger: ".o_field_widget[name=ub_jam_selesai] input", run: "text 15:00" },
        { trigger: ".o_form_button_save" },
        tersimpan,
    ],
});

// G3 / TC-PRICE-05: Manajer mengubah harga di POS, mengisi Alasan Harga, lalu membayar; server menerima dan mengaudit.
tours.add("ub_qa_alasan_harga", {
    test: true,
    steps: () => [
        FloorScreen.clickTable("Meja 02"),
        ProductScreen.clickDisplayedProduct("Es Teh Manis"),
        ProductScreen.pressNumpad("Price"),
        ProductScreen.modeIsActive("Price"),
        // Numpad membuang >2 tekanan dalam satu jeda (pelindung pemindai), jadi dua digit per langkah.
        ProductScreen.pressNumpad("5", "0"),
        { content: "harga baris menjadi 50", trigger: ".orderline.selected:contains('50.00')", isCheck: true },
        ProductScreen.pressNumpad("0", "0"),
        { content: "harga baris menjadi 5.000", trigger: ".orderline.selected:contains('5,000.00')", isCheck: true },
        { trigger: ".control-button:contains('Alasan Harga')" },
        TextInputPopup.isShown(),
        TextInputPopup.inputText("Kompensasi keluhan pelanggan"),
        TextInputPopup.clickConfirm(),
        ProductScreen.clickPayButton(),
        PaymentScreen.clickPaymentMethod("Tunai"),
        PaymentScreen.clickValidate(),
        ReceiptScreen.isShown(),
    ].flat(),
});

// G6 / TC-TBL-03: popup Selesai Sesi menampilkan rincian per periode tarif, satu periode per baris.
tours.add("ub_qa_rincian_periode", {
    test: true,
    steps: () => [
        FloorScreen.clickTable("Meja 03"),
        { trigger: ".control-button:contains('Selesai Sesi')" },
        {
            trigger: ".popup-confirm main:contains('Rincian periode tarif:'):contains('Early Time'):contains('Reguler')",
            run() {
                const main = document.querySelector(".popup-confirm main");
                const baris = main.innerText.split("\n").filter((b) => b.includes("/jam)"));
                if (getComputedStyle(main).whiteSpace !== "pre-line" || baris.length < 3) {
                    throw new Error(`Rincian tidak per baris: ${getComputedStyle(main).whiteSpace} / ${baris.length}`);
                }
            },
        },
        { trigger: ".popup-confirm .button.confirm" },
        { trigger: ".orderline .product-name:contains('Sewa Meja')", isCheck: true },
    ].flat(),
});

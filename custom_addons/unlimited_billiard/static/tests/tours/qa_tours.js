/** @odoo-module */

import { registry } from "@web/core/registry";
import * as FloorScreen from "@pos_restaurant/../tests/tours/helpers/FloorScreenTourMethods";
import * as ProductScreen from "@point_of_sale/../tests/tours/helpers/ProductScreenTourMethods";
import * as TextInputPopup from "@point_of_sale/../tests/tours/helpers/TextInputPopupTourMethods";
import * as PaymentScreen from "@point_of_sale/../tests/tours/helpers/PaymentScreenTourMethods";

// Skenario QA Handoff 03 (TC-OPN-04, TC-PRICE-04/05, TC-SHF-03, TC-TBL-03) yang dijalankan otomatis oleh
// tests/test_ui_qa.py (Chrome headless). Rupiah POS memakai spasi tak terputus, jadi dicek tanpa awalan "Rp".
const tours = registry.category("web_tour.tours");
const tersimpan = { trigger: ".o_form_status_indicator_buttons.invisible", isCheck: true };
const tanpaDialog = { trigger: "body:not(:has(.modal))", isCheck: true };
const status = (label) => ({ trigger: `.o_statusbar_status .o_arrow_button_current:contains('${label}')`, isCheck: true });
const tutupDialog = (teks) => [
    { trigger: `.modal-content:contains('${teks}')`, isCheck: true },
    { trigger: ".modal-footer .btn-primary" },
    tanpaDialog,
];

function readonly(field) {
    // Field readonly yang kosong tidak berukuran (tak dianggap terlihat oleh tour), jadi dicek lewat form.
    return {
        content: `${field} readonly`,
        trigger: ".o_form_view .o_field_widget[name=penyerah_id]",
        run() {
            const el = document.querySelector(`.o_field_widget[name=${field}]`);
            if (el.querySelector("textarea, input") || !el.classList.contains("o_readonly_modifier")) {
                throw new Error(`${field} masih bisa diisi: ${el.outerHTML}`);
            }
        },
    };
}

// Numpad POS membuang >2 tekanan dalam satu jeda (pelindung pemindai), jadi dua digit per langkah.
const ubahHarga5000 = (meja) => [
    FloorScreen.clickTable(meja),
    ProductScreen.clickDisplayedProduct("Es Teh Manis"),
    ProductScreen.pressNumpad("Price"),
    ProductScreen.modeIsActive("Price"),
    ProductScreen.pressNumpad("5", "0"),
    { content: "harga baris menjadi 50", trigger: ".orderline.selected:contains('50.00')", isCheck: true },
    ProductScreen.pressNumpad("0", "0"),
    { content: "harga baris menjadi 5.000", trigger: ".orderline.selected:contains('5,000.00')", isCheck: true },
];
const isiAlasan = (alasan) => [
    { trigger: ".control-button:contains('Alasan Harga')" },
    TextInputPopup.isShown(),
    TextInputPopup.inputText(alasan),
    TextInputPopup.clickConfirm(),
];
const bayarTunai = () => [
    ProductScreen.clickPayButton(),
    PaymentScreen.clickPaymentMethod("Tunai"),
    PaymentScreen.clickValidate(),
];
// Penolakan server yang memang diuji juga dicetak POS sebagai console.error RPC_ERROR, padahal HttpCase Odoo 17
// menggagalkan test untuk setiap console.error. Khusus pesan RPC_ERROR diturunkan menjadi warning; error lain tetap gagal.
const terimaPenolakanServer = {
    content: "penolakan server diharapkan",
    trigger: ".pos",
    run() {
        const asli = console.error.bind(console);
        console.error = (...args) => (args.map(String).join(" ").includes("RPC_ERROR") ? console.warn : asli)(...args);
    },
};
const popupError = (teks) => [
    { content: `server menolak: ${teks}`, trigger: `.popup-error .modal-body:contains('${teks}')`, isCheck: true },
    { trigger: ".popup-error .footer .cancel" },
];

// TC-OPN-04 (UC-14 langkah 9–10): isi jumlah fisik → otomatis Dihitung; Ajukan ditolak selama ada bahan belum
// dihitung; Tandai Semua Dihitung lewat dialog konfirmasi; Ajukan berhasil.
tours.add("ub_qa_opname_dihitung", {
    test: true,
    steps: () => [
        { trigger: ".o_form_view .alert-warning:contains('belum ditandai Dihitung')", isCheck: true },
        { trigger: ".o_field_one2many[name=line_ids] th:contains('Dihitung')", isCheck: true },
        { trigger: ".o_field_one2many[name=line_ids] .o_data_row:first-child td[name=jumlah_fisik]" },
        { trigger: ".o_field_one2many[name=line_ids] .o_data_row:first-child td[name=jumlah_fisik] input", run: "text 1234" },
        { trigger: ".o_form_button_save" },
        tersimpan,
        { trigger: ".o_field_one2many[name=line_ids] .o_data_row:first-child td[name=sudah_dihitung] input:checked", isCheck: true },
        { trigger: "button[name=action_ajukan]" },
        ...tutupDialog("belum ditandai Dihitung"),
        status("Draf"),
        { trigger: "button[name=action_tandai_semua_dihitung]" },
        { trigger: ".modal-footer .btn-primary" },
        tanpaDialog,
        { trigger: ".o_form_view:not(:has(button[name=action_tandai_semua_dihitung])):not(:has(.alert-warning))", isCheck: true },
        { trigger: "button[name=action_ajukan]" },
        status("Menunggu Validasi"),
    ],
});

// TC-SHF-03: filter Tanpa Konfirmasi hanya memuat catatan menunggu konfirmasi dan keberatan.
tours.add("ub_qa_serah_terima_filter", {
    test: true,
    steps: () => [
        { trigger: ".o_searchview_dropdown_toggler" },
        { trigger: ".o_filter_menu .o_menu_item:contains('Tanpa Konfirmasi')" },
        { trigger: ".o_searchview_facet:contains('Tanpa Konfirmasi')", isCheck: true },
        // Tunggu daftar dimuat ulang: catatan Terkonfirmasi hilang, menunggu konfirmasi dan keberatan tetap ada.
        {
            trigger: ".o_list_view:not(:has(td[name=status]:contains('Terkonfirmasi')))"
                + ":has(td[name=status]:contains('Keberatan')):has(td[name=status]:contains('Menunggu Konfirmasi'))",
            isCheck: true,
        },
    ],
});

// TC-SHF-03: selain penerima, catatan penerima hanya tampil (readonly).
tours.add("ub_qa_catatan_penerima_readonly", {
    test: true,
    steps: () => [
        { trigger: ".o_field_widget[name=catatan]:has(textarea)", isCheck: true },
        readonly("catatan_penerima"),
    ],
});

// TC-SHF-03: penerima mengisi catatan penerima lalu Konfirmasi; setelah final isi terkunci, Log note tetap bisa.
tours.add("ub_qa_catatan_penerima_diisi", {
    test: true,
    steps: () => [
        { trigger: ".o_field_widget[name=catatan_penerima] textarea", run: "text Stok ayam sudah saya cek ulang" },
        { trigger: ".o_form_button_save" },
        tersimpan,
        { trigger: "button[name=action_konfirmasi]" },
        status("Terkonfirmasi"),
        readonly("catatan_penerima"),
        { trigger: ".o-mail-Chatter-logNote" },
        { trigger: ".o-mail-Composer-input", run: "text Ayam fillet dicek ulang setelah final" },
        { trigger: ".o-mail-Composer-send:enabled" },
        { trigger: ".o-mail-Message-body:contains('dicek ulang setelah final')", isCheck: true },
    ],
});

// TC-PRICE-04: Manajer mengubah jam berlaku Early Time dari form pricelist.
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

// TC-PRICE-04: Member Malam 18.00–24.00 bertumpang tindih dengan Member (00.00–19.00) → ditolak.
tours.add("ub_qa_aturan_sewa_tumpang_tindih", {
    test: true,
    steps: () => [
        { trigger: ".o_field_widget[name=ub_jam_mulai] input", run: "text 18:00" },
        { trigger: ".o_form_button_save" },
        ...tutupDialog("tumpang tindih"),
        { trigger: ".o_form_button_cancel" },
        tersimpan,
    ],
});

// TC-PRICE-05: Manajer tanpa alasan → ditolak server; setelah Alasan Harga diisi, pembayaran diterima.
tours.add("ub_qa_alasan_harga", {
    test: true,
    steps: () => [
        terimaPenolakanServer,
        ubahHarga5000("Meja 02"),
        bayarTunai(),
        popupError("Isi alasan perubahan harga"),
        PaymentScreen.clickBack(),
        isiAlasan("Kompensasi keluhan pelanggan"),
        ProductScreen.clickPayButton(),
        PaymentScreen.clickValidate(),
        // Popup tiket Kitchen (printer simulasi) bisa muncul di atas setruk; setruk dicek di luar modal.
        { content: "setruk tampil", trigger: ".pos .receipt-screen", in_modal: false, isCheck: true },
    ].flat(Infinity),
});

// TC-PRICE-05: Admin tidak bisa mengubah harga (Price nonaktif, tanpa tombol Alasan Harga); diskon yang masih bisa
// diketik Admin ditolak server.
tours.add("ub_qa_alasan_harga_admin", {
    test: true,
    steps: () => [
        terimaPenolakanServer,
        FloorScreen.clickTable("Meja 04"),
        ProductScreen.clickDisplayedProduct("Es Teh Manis"),
        { trigger: "div.numpad button.col:contains('Price'):disabled", isCheck: true },
        { trigger: ".control-buttons:not(:has(.control-button:contains('Alasan Harga')))", isCheck: true },
        ProductScreen.pressNumpad("% Disc"),
        ProductScreen.modeIsActive("% Disc"),
        ProductScreen.pressNumpad("1", "0"),
        { content: "diskon 10%", trigger: ".orderline.selected:contains('7,200.00')", isCheck: true },
        bayarTunai(),
        popupError("Perubahan harga hanya oleh Manajer"),
    ].flat(Infinity),
});

// TC-TBL-03 (UC-09 langkah 8): sesi nonmember 13.30–15.30 → popup 2 periode, total 59.000; setruk memuat rinciannya.
tours.add("ub_qa_rincian_periode", {
    test: true,
    steps: () => [
        FloorScreen.clickTable("Meja 03"),
        { trigger: ".control-button:contains('Selesai Sesi')" },
        { trigger: ".popup-confirm main:contains('13:30–14:30 · Early Time'):contains('22,000.00/jam) · 60 mnt')", isCheck: true },
        { trigger: ".popup-confirm main:contains('14:30–15:30 · Reguler'):contains('37,000.00/jam) · 60 mnt')", isCheck: true },
        { trigger: ".popup-confirm main:contains('Durasi aktual 120 menit, ditagihkan 120 menit')", isCheck: true },
        {
            trigger: ".popup-confirm main:contains('Total biaya sewa')",
            run() {
                const main = document.querySelector(".popup-confirm main");
                const total = main.innerText.split("\n").find((b) => b.startsWith("Total biaya sewa"));
                if (getComputedStyle(main).whiteSpace !== "pre-line" || !total.includes("59,000.00")) {
                    throw new Error(`Rincian salah: ${getComputedStyle(main).whiteSpace} / ${total}`);
                }
            },
        },
        { trigger: ".popup-confirm .button.confirm" },
        { trigger: ".orderline:contains('Sewa Meja'):contains('59,000.00')", isCheck: true },
        { trigger: ".orderline:contains('Sewa Meja'):contains('13:30–14:30 Early Time 22.000/jam')", isCheck: true },
    ].flat(Infinity),
});

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase

from .common import buka_sesi_kas, data_pesanan, kirim_pesanan


class TestKas(TransactionCase):
    """R-07 / FR-10 UC-05/12: kas awal wajib, selisih wajib keterangan, transaksi terkunci, koreksi Manajer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina, cls.bayu, cls.hendra = ref("unlimited_billiard.user_rina"), ref("unlimited_billiard.user_bayu"), \
            ref("unlimited_billiard.user_hendra")
        cls.env_admin = cls.env(user=cls.rina)
        cls.config = ref("unlimited_billiard.pos_config_kasir_admin").with_user(cls.rina)
        cls.tunai, cls.qris = ref("unlimited_billiard.pm_tunai"), ref("unlimited_billiard.pm_qris")
        cls.es_teh = ref("unlimited_billiard.m09")

    def test_kas_awal_wajib_sebelum_transaksi(self):
        self.config.open_ui()
        self.assertEqual(self.config.current_session_id.state, "opening_control")
        data = data_pesanan(self.env_admin, [(self.es_teh, 1)], uid="uji-kas-00", sesi=self.config.current_session_id)
        with self.assertRaises(UserError):
            kirim_pesanan(self.env_admin, data, draft=False)

    def _sesi_dengan_transaksi(self):
        sesi = buka_sesi_kas(self.env_admin, kas_awal=100000)
        kirim_pesanan(self.env_admin, data_pesanan(self.env_admin, [(self.es_teh, 2)], uid="uji-kas-01"), False)
        gabung = data_pesanan(self.env_admin, [(self.es_teh, 3)], uid="uji-kas-02",
                              bayar=[(self.tunai, 10000), (self.qris, 14000)])
        order = kirim_pesanan(self.env_admin, gabung, False)
        self.assertEqual(order.state, "paid")
        return sesi, order

    def _tutup(self, sesi, dihitung, catatan):
        sesi.post_closing_cash_details(dihitung)
        sesi.update_closing_control_state_session(catatan)
        return sesi.close_session_from_ui()

    def test_selisih_wajib_keterangan_lalu_terkunci_dan_dikoreksi(self):
        sesi, order = self._sesi_dengan_transaksi()
        # Kas seharusnya = kas awal 100.000 + tunai (10.000 + 16.000 dari pesanan lunas tunai).
        seharusnya = sesi.cash_register_balance_end
        self.assertEqual(seharusnya, 126000)
        self.assertFalse(self._tutup(sesi, seharusnya - 1000, "")["successful"])
        with self.assertRaises(UserError), self.env.cr.savepoint():
            sesi.action_pos_session_closing_control()  # jalur tutup dari backend juga ditolak
        self.assertNotEqual(sesi.state, "closed")
        self._tutup(sesi, seharusnya - 1000, "Uang kembalian Rp1.000 terselip")
        self.assertEqual(sesi.state, "closed")
        self.assertEqual((sesi.ub_kas_seharusnya, sesi.ub_selisih_kas), (seharusnya, -1000))
        # G4 (STD 1.1.c): status kas turunan sebelum koreksi.
        self.assertEqual(sesi.ub_status_kas, "ditutup")
        self.assertEqual(self.env["ub.laporan.kas"].search([("sesi", "=", sesi.name)]).status_kas, "ditutup")

        order_admin = order.with_user(self.rina)
        with self.assertRaises(UserError):
            order_admin.write({"partner_id": self.env.ref("unlimited_billiard.pelanggan_andi").id})
        with self.assertRaises(UserError):
            order_admin.lines[0].write({"qty": 1})
        with self.assertRaises(UserError):
            order_admin.payment_ids[0].write({"amount": 1})

        with self.assertRaises(AccessError):
            self.env["ub.koreksi.kas"].with_user(self.rina).create(
                {"session_id": sesi.id, "nilai_sesudah": seharusnya, "alasan": "x"})
        with self.assertRaises(UserError):
            self.env["ub.koreksi.kas"].with_user(self.bayu).create(
                {"session_id": sesi.id, "nilai_sesudah": seharusnya, "alasan": " "})
        koreksi = self.env["ub.koreksi.kas"].with_user(self.bayu).create(
            {"session_id": sesi.id, "nilai_sesudah": seharusnya, "alasan": "Rp1.000 ditemukan di laci"})
        self.assertEqual((koreksi.nilai_sebelum, koreksi.selisih_koreksi, koreksi.dibuat_oleh),
                         (seharusnya - 1000, 1000, self.bayu))
        with self.assertRaises(UserError):
            koreksi.with_user(self.bayu).write({"nilai_sesudah": 0})

        rekap = self.env["ub.laporan.kas"].with_user(self.hendra).search([("sesi", "=", sesi.name)])
        self.assertEqual((rekap.tunai, rekap.qris, rekap.edc, rekap.total), (26000, 14000, 0, 40000))
        self.assertEqual((rekap.selisih_kas, rekap.koreksi, rekap.selisih_akhir), (-1000, 1000, 0))
        # G4: sesi berstatus Dikoreksi di sesi dan rekap (dibaca Owner), alasan tercatat di chatter sesi.
        self.assertEqual(sesi.ub_status_kas, "dikoreksi")
        self.assertEqual(rekap.status_kas, "dikoreksi")
        self.assertTrue(sesi.message_ids.filtered(lambda m: "Rp1.000 ditemukan di laci" in (m.body or "")))
        self.assertEqual(rekap.keterangan, "Uang kembalian Rp1.000 terselip")
        self.assertTrue(rekap.export_data(["sesi", "user_id", "tunai", "edc", "qris", "total", "selisih_akhir",
                                           "keterangan"])["datas"])

    def test_koreksi_bernilai_nol_tetap_dikoreksi(self):
        sesi, _order = self._sesi_dengan_transaksi()
        self.assertEqual(sesi.ub_status_kas, "terbuka")
        self.assertTrue(self._tutup(sesi, sesi.cash_register_balance_end, "")["successful"])
        self.env["ub.koreksi.kas"].with_user(self.bayu).create(
            {"session_id": sesi.id, "nilai_sesudah": sesi.cash_register_balance_end_real, "alasan": "Hitung ulang, sama"})
        self.assertEqual(sesi.ub_status_kas, "dikoreksi")
        rekap = self.env["ub.laporan.kas"].search([("sesi", "=", sesi.name)])
        self.assertEqual((rekap.koreksi, rekap.status_kas), (0, "dikoreksi"))

    def test_hari_h_kas_awal_masuk_kas_seharusnya(self):
        """FR-10 Hari H: kas awal 500.000 + tunai 139.000 (EDC/QRIS bukan tunai), dihitung 638.000 → seharusnya
        639.000, selisih −1.000. Keterangan kosong ditolak dengan pesan jelas; Admin tetap bisa membuka form sesi."""
        sesi = buka_sesi_kas(self.env_admin, kas_awal=500000)
        env_bayu = self.env(user=self.bayu)  # Manajer boleh menetapkan harga, cukup satu pesanan 561.000
        data = data_pesanan(env_bayu, [(self.es_teh, 1, {"price_unit": 561000, "ub_alasan_harga": "Fixture Hari H"})],
                            uid="uji-kas-hari-h", sesi=sesi,
                            bayar=[(self.tunai, 139000), (self.env.ref("unlimited_billiard.pm_edc"), 47000),
                                   (self.qris, 375000)])
        self.assertEqual(kirim_pesanan(env_bayu, data, False).state, "paid")
        self.env.invalidate_all()  # kas seharusnya dihitung ulang seperti pada request baru
        self.assertEqual((sesi.cash_register_balance_end, sesi.cash_register_difference), (639000, -639000))

        sesi.post_closing_cash_details(638000)
        sesi.update_closing_control_state_session("")
        hasil = sesi.close_session_from_ui()
        self.assertFalse(hasil["successful"])
        self.assertFalse(hasil["redirect"], "popup tutup kasir tetap terbuka untuk mengisi keterangan")
        self.assertIn("Rp -1.000", hasil["message"])
        self.assertEqual(sesi.state, "closing_control")

        # D10: setelah penolakan Admin membuka form sesi dari daftar/dashboard (web client membaca field view).
        Sesi = self.env["pos.session"].with_user(self.rina)
        arch = etree.fromstring(Sesi.get_views([(False, "form")])["views"]["form"]["arch"])
        nama_field = set(arch.xpath("//field[not(ancestor::field)]/@name"))
        self.assertNotIn("ub_koreksi_ids", nama_field, "koreksi kas hanya untuk Manajer")
        Sesi.browse(sesi.id).web_read({nama: {} for nama in nama_field})

        self.assertTrue(self._tutup(sesi, 638000, "kurang uang receh")["successful"])
        self.assertEqual(sesi.state, "closed")
        self.assertEqual((sesi.ub_kas_seharusnya, sesi.ub_selisih_kas), (639000, -1000))
        selisih_jurnal = sesi.sudo().statement_line_ids.filtered(lambda l: "closing" in (l.payment_ref or ""))
        self.assertEqual(selisih_jurnal.mapped("amount"), [-1000])
        rekap = self.env["ub.laporan.kas"].with_user(self.hendra).search([("sesi", "=", sesi.name)])
        self.assertEqual((rekap.kas_awal, rekap.tunai, rekap.edc, rekap.qris, rekap.kas_seharusnya, rekap.kas_dihitung,
                          rekap.selisih_kas), (500000, 139000, 47000, 375000, 639000, 638000, -1000))
        self.assertEqual(rekap.keterangan, "kurang uang receh")

    def test_pembayaran_kurang_ditolak(self):
        buka_sesi_kas(self.env_admin)
        data = data_pesanan(self.env_admin, [(self.es_teh, 2)], uid="uji-kas-03", bayar=[(self.tunai, 10000)])
        with self.assertRaises(UserError):
            kirim_pesanan(self.env_admin, data, False)

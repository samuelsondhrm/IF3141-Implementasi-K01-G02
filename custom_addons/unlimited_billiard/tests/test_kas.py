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
        # Odoo 17: kas seharusnya = saldo dihitung sesi sebelumnya + transaksi tunai sesi ini.
        seharusnya = sesi.cash_register_balance_end
        with self.assertRaises(UserError):
            self._tutup(sesi, seharusnya - 1000, "")
        self.assertNotEqual(sesi.state, "closed")
        self._tutup(sesi, seharusnya - 1000, "Uang kembalian Rp1.000 terselip")
        self.assertEqual(sesi.state, "closed")
        self.assertEqual((sesi.ub_kas_seharusnya, sesi.ub_selisih_kas), (seharusnya, -1000))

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
        self.assertEqual(rekap.keterangan, "Uang kembalian Rp1.000 terselip")
        self.assertTrue(rekap.export_data(["sesi", "user_id", "tunai", "edc", "qris", "total", "selisih_akhir",
                                           "keterangan"])["datas"])

    def test_pembayaran_kurang_ditolak(self):
        buka_sesi_kas(self.env_admin)
        data = data_pesanan(self.env_admin, [(self.es_teh, 2)], uid="uji-kas-03", bayar=[(self.tunai, 10000)])
        with self.assertRaises(UserError):
            kirim_pesanan(self.env_admin, data, False)

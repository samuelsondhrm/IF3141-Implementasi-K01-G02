from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase

from .common import data_pesanan, kirim_pesanan, stok

ALASAN = "Kompensasi keluhan pelanggan"


class TestAuditHarga(TransactionCase):
    """G3 (UC-11 langkah 13, FR-13 uji negatif 3): harga di luar aturan wajib alasan Manajer + audit immutable."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.bayu, cls.rina = ref("unlimited_billiard.user_bayu"), ref("unlimited_billiard.user_rina")
        cls.ujang, cls.hendra = ref("unlimited_billiard.user_ujang"), ref("unlimited_billiard.user_hendra")
        cls.kopi_susu, cls.kopi = ref("unlimited_billiard.m07"), ref("unlimited_billiard.b11")
        cls.Audit = cls.env["ub.audit.harga"]

    def _data(self, user, alasan=None, uid="uji-audit-01", bayar=False):
        opsi = {"price_unit": 15000, "uuid": "baris-audit-01"}
        if alasan:
            opsi["ub_alasan_harga"] = alasan
        return data_pesanan(self.env(user=user), [(self.kopi_susu, 1, opsi)], uid=uid, bayar=bayar)

    def test_manajer_tanpa_alasan_ditolak(self):
        awal = stok(self.kopi)
        with self.assertRaisesRegex(UserError, "Alasan Harga"), self.cr.savepoint():
            kirim_pesanan(self.env(user=self.bayu), self._data(self.bayu), draft=True)
        self.assertEqual(stok(self.kopi), awal)
        self.assertFalse(self.Audit.search_count([]))

    def test_manajer_dengan_alasan_tercatat_sekali(self):
        env_bayu = self.env(user=self.bayu)
        order = kirim_pesanan(env_bayu, self._data(self.bayu, ALASAN), draft=True)
        self.assertEqual(order.lines.ub_alasan_harga, ALASAN)
        audit = self.Audit.search([])
        self.assertEqual(len(audit), 1)
        self.assertEqual((audit.jenis, audit.aktor_id, audit.order_id), ("transaksi", self.bayu, order))
        self.assertEqual((audit.harga_baru, audit.alasan, audit.line_uuid), (15000, ALASAN, "baris-audit-01"))
        self.assertNotEqual(audit.harga_master, 15000)
        kirim_pesanan(env_bayu, self._data(self.bayu, ALASAN), draft=True)  # simpan ulang
        # Pembayaran diterima Admin: baris yang sudah disetujui Manajer tidak ditolak dan tidak dicatat ulang.
        env_rina = self.env(user=self.rina)
        lunas = kirim_pesanan(env_rina, self._data(self.rina, ALASAN, bayar=True), draft=False)
        self.assertEqual(lunas, order)
        self.assertEqual(order.state, "paid")
        self.assertEqual(self.Audit.search_count([]), 1)

    def test_admin_tetap_ditolak(self):
        with self.assertRaises(UserError), self.cr.savepoint():
            kirim_pesanan(self.env(user=self.rina), self._data(self.rina, ALASAN), draft=True)
        # Diskon saja (harga master) juga ditolak, walau tombol % Disc sudah nonaktif untuk Admin di POS.
        diskon = data_pesanan(self.env(user=self.rina), [(self.kopi_susu, 1, {"discount": 10})], uid="uji-audit-02")
        with self.assertRaisesRegex(UserError, "hanya oleh Manajer"), self.cr.savepoint():
            kirim_pesanan(self.env(user=self.rina), diskon, draft=True)
        self.assertFalse(self.Audit.search_count([]))

    def test_audit_immutable_dan_akses(self):
        kirim_pesanan(self.env(user=self.bayu), self._data(self.bayu, ALASAN), draft=True)
        audit = self.Audit.with_user(self.bayu).search([])
        self.assertEqual(len(audit), 1)
        with self.assertRaises(UserError):
            audit.write({"alasan": "diubah"})
        with self.assertRaises(UserError):
            audit.unlink()
        for user in (self.rina, self.ujang, self.hendra):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.Audit.with_user(user).search([])

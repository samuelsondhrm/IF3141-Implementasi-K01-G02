from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase

from .test_sesi_meja import wib


class TestAturanHarga(TransactionCase):
    """G2 (UC-04, D-15): jam berlaku aturan sewa diatur Manajer, divalidasi, dan diaudit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.Sesi = cls.env["ub.sesi.meja"]
        cls.Sesi.search([("status", "!=", "selesai")]).status = "selesai"
        cls.meja = ref("unlimited_billiard.meja_03")
        cls.andi = ref("unlimited_billiard.pelanggan_andi")  # member aktif
        cls.rizky = ref("unlimited_billiard.pelanggan_rizky")  # bukan member
        cls.bayu = ref("unlimited_billiard.user_bayu")
        cls.reguler = ref("unlimited_billiard.pricelist_reguler")
        cls.early = ref("unlimited_billiard.pricelist_early_time")
        cls.member_malam = ref("unlimited_billiard.pricelist_member_malam")

    def _sesi(self, mulai, selesai, partner=None):
        rec = self.Sesi.create({"meja_id": self.meja.id, "jam_mulai": mulai, "partner_id": (partner or self.rizky).id})
        rec.write({"jam_selesai": selesai, "status": "selesai"})
        return rec

    def test_default_identik(self):
        self.assertEqual(self._sesi(wib(13, 30), wib(15, 30)).biaya_sewa, 59000)
        self.assertEqual(self._sesi(wib(18), wib(20), self.andi).biaya_sewa, 29600)
        self.assertEqual(self._sesi(wib(19), wib(21), self.andi).biaya_sewa, 59200)
        self.assertEqual(self._sesi(wib(10, 45), wib(12, 45)).biaya_sewa, 44000)

    def test_manajer_ubah_jam_early(self):
        self.early.with_user(self.bayu).write({"ub_jam_mulai": 11, "ub_jam_selesai": 15})
        # 13.30–15.00 Early (90 menit × 22.000/60) + 15.00–15.30 Reguler (30 menit × 37.000/60)
        self.assertEqual(self._sesi(wib(13, 30), wib(15, 30)).biaya_sewa, 51500)

    def test_tumpang_tindih_ditolak(self):
        bayu_env = self.env(user=self.bayu)
        kasus = [
            lambda: self.member_malam.with_user(self.bayu).write({"ub_jam_mulai": 18}),  # bentrok Member 0–19
            lambda: bayu_env["product.pricelist"].create({"name": "Dasar Kedua", "ub_aturan_sewa": True}),
            lambda: self.early.with_user(self.bayu).write({"ub_jam_mulai": 15, "ub_jam_selesai": 14}),
            lambda: self.reguler.item_ids.with_user(self.bayu).write({"fixed_price": -1}),
        ]
        for i, ubah in enumerate(kasus):
            with self.subTest(kasus=i), self.assertRaises(ValidationError), self.cr.savepoint():
                ubah()

    def test_hanya_manajer(self):
        for xmlid in ("user_rina", "user_ujang", "user_hendra"):
            user = self.env.ref("unlimited_billiard." + xmlid)
            with self.subTest(user=xmlid):
                with self.assertRaises(AccessError):
                    self.early.with_user(user).write({"ub_jam_mulai": 11})
                with self.assertRaises(AccessError):
                    self.early.item_ids.with_user(user).write({"fixed_price": 1000})

    def test_historis_tidak_berubah(self):
        rec = self._sesi(wib(13, 30), wib(15, 30))
        self.assertEqual(rec.biaya_sewa, 59000)
        self.early.with_user(self.bayu).write({"ub_jam_mulai": 11, "ub_jam_selesai": 15})
        rec.invalidate_recordset()
        self.assertEqual(rec.biaya_sewa, 59000)

    def test_perubahan_aturan_diaudit(self):
        Audit = self.env["ub.audit.harga"]
        self.early.with_user(self.bayu).write({"ub_jam_mulai": 11, "ub_jam_selesai": 15})
        audit = Audit.search([("jenis", "=", "aturan")])
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit.aktor_id, self.bayu)
        self.assertEqual(audit.pricelist_id, self.early)
        self.assertIn("10:30", audit.sebelum)
        self.assertIn("11:00", audit.sesudah)
        # Nilai tarif lewat baris pricelist juga tercatat.
        self.early.item_ids.with_user(self.bayu).write({"fixed_price": 25000})
        audit = Audit.search([("jenis", "=", "aturan")], limit=1)
        self.assertIn("Rp22.000", audit.sebelum)
        self.assertIn("Rp25.000", audit.sesudah)
        self.assertEqual(Audit.search_count([("jenis", "=", "aturan")]), 2)

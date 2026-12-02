from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestSerahTerima(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ujang = cls.env.ref("unlimited_billiard.user_ujang")
        cls.fajar = cls.env.ref("unlimited_billiard.user_fajar")
        cls.Serah = cls.env["ub.serah.terima.shift"]

    def _buat(self):
        return self.Serah.with_user(self.ujang).create({"penerima_id": self.fajar.id})

    def test_isi_bahan_kritis_dan_selisih(self):
        rec = self._buat()
        # 7 bahan bertag Bahan Kritis, stok sistem = stok awal data dummy
        self.assertEqual(len(rec.detail_ids), 7)
        ayam = rec.detail_ids.filtered(lambda d: d.bahan_id == self.env.ref("unlimited_billiard.b04"))
        self.assertEqual(ayam.stok_sistem, 6)
        self.assertFalse(ayam.is_berbeda)
        ayam.hitung_cepat = 5.9
        self.assertTrue(ayam.is_berbeda)

    def test_konfirmasi_hanya_oleh_penerima(self):
        rec = self._buat()
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).action_konfirmasi()
        rec.with_user(self.fajar).action_konfirmasi()
        self.assertEqual(rec.status, "terkonfirmasi")
        with self.assertRaises(UserError):
            rec.with_user(self.fajar).action_konfirmasi()

    def test_keberatan_wajib_alasan(self):
        rec = self._buat().with_user(self.fajar)
        with self.assertRaises(UserError):
            rec.action_catat_keberatan()
        rec.keberatan = "Ayam fillet kurang 0,1 kg"
        rec.action_catat_keberatan()
        self.assertEqual(rec.status, "keberatan")

    def test_penyerah_bukan_penerima(self):
        with self.assertRaises(ValidationError):
            self.Serah.with_user(self.ujang).create({"penerima_id": self.ujang.id})

    # --- R-10: penanda masalah, final terkunci, penerima harus Kitchen ----------------------------------------

    def test_penanda_bermasalah(self):
        rec = self._buat()
        self.assertFalse(rec.is_bermasalah)
        rec.detail_ids[0].kondisi_bermasalah = True
        rec.detail_ids[0].kondisi = "Kemasan bocor"
        self.assertTrue(rec.is_bermasalah)
        rec.detail_ids[0].kondisi_bermasalah = False
        rec.detail_ids[1].hitung_cepat += 1
        self.assertTrue(rec.is_bermasalah)

    def test_final_terkunci(self):
        rec = self._buat()
        with self.assertRaises(UserError):
            rec.detail_ids[0].with_user(self.fajar).hitung_cepat = 1  # penerima tidak mengubah hitungan
        rec.with_user(self.fajar).action_konfirmasi()
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).write({"catatan": "ubah"})
        with self.assertRaises(UserError):
            rec.detail_ids[0].with_user(self.ujang).hitung_cepat = 1
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).unlink()
        with self.assertRaises(UserError):
            rec.with_user(self.fajar).write({"status": "keberatan"})

    def test_penerima_harus_kitchen(self):
        with self.assertRaises(ValidationError):
            self.Serah.with_user(self.ujang).create({"penerima_id": self.env.ref("unlimited_billiard.user_rina").id})

    # --- G5: STD 1.1.e / UC-16/17, FR-05 langkah 6 dan uji negatif 2–3 ------------------------------------------

    def test_penanda_tanpa_konfirmasi(self):
        rec = self._buat()
        self.assertTrue(rec.is_tanpa_konfirmasi)
        rec.with_user(self.fajar).action_konfirmasi()
        self.assertFalse(rec.is_tanpa_konfirmasi)
        keberatan = self._buat().with_user(self.fajar)
        keberatan.keberatan = "Telur kurang 2 butir"
        keberatan.action_catat_keberatan()
        self.assertTrue(keberatan.is_tanpa_konfirmasi)
        self.assertEqual(self.Serah.search([("is_tanpa_konfirmasi", "=", True), ("id", "in", (rec | keberatan).ids)]),
                         keberatan)

    def test_catatan_penerima_hanya_penerima(self):
        rec = self._buat()
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).write({"catatan_penerima": "ditulis penyerah"})
        rec.with_user(self.fajar).write({"catatan_penerima": "Diterima, kulkas 2 dingin"})
        rec.with_user(self.fajar).action_konfirmasi()
        self.assertEqual(rec.catatan_penerima, "Diterima, kulkas 2 dingin")

    def test_keterangan_pasca_final_lewat_chatter(self):
        rec = self._buat()
        rec.with_user(self.fajar).action_konfirmasi()
        for user in (self.fajar, self.ujang, self.env.ref("unlimited_billiard.user_bayu")):
            with self.subTest(user=user.login):
                rec.with_user(user).message_post(body="Keterangan tambahan %s" % user.login, message_type="comment",
                                                 subtype_xmlid="mail.mt_note")
        self.assertEqual(len(rec.message_ids.filtered(lambda m: "Keterangan tambahan" in (m.body or ""))), 3)
        with self.assertRaises(UserError):
            rec.with_user(self.fajar).write({"catatan": "ubah isi"})
        with self.assertRaises(UserError):
            rec.with_user(self.fajar).write({"catatan_penerima": "ubah setelah final"})

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase


class TestStockOpname(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ujang = cls.env.ref("unlimited_billiard.user_ujang")
        cls.bayu = cls.env.ref("unlimited_billiard.user_bayu")
        cls.ayam = cls.env.ref("unlimited_billiard.b04")
        cls.Opname = cls.env["ub.stock.opname"]

    def _ajukan(self, kurang=1.0):
        rec = self.Opname.with_user(self.ujang).create({})
        # G1: semua bahan wajib Dihitung sebelum diajukan.
        rec.line_ids.with_user(self.ujang).write({"sudah_dihitung": True})
        line = rec.line_ids.filtered(lambda l: l.bahan_id == self.ayam)
        line.jumlah_fisik = line.stok_sistem - kurang
        rec.action_ajukan()
        return rec, line

    def test_hitung_persen_selisih(self):
        rec, line = self._ajukan()
        self.assertTrue(rec.line_ids)
        self.assertEqual(line.selisih_rupiah, -self.ayam.standard_price)
        nilai_sistem = sum(l.stok_sistem * l.harga_pokok for l in rec.line_ids)
        self.assertAlmostEqual(rec.persen_selisih, self.ayam.standard_price / nilai_sistem * 100, places=2)
        self.assertEqual(rec.status, "menunggu_validasi")

    def test_kitchen_tidak_bisa_validasi(self):
        rec, _line = self._ajukan()
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).action_validasi()
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).action_kembalikan()

    def test_kembalikan_wajib_catatan(self):
        rec, _line = self._ajukan()
        rec = rec.with_user(self.bayu)
        with self.assertRaises(UserError):
            rec.action_kembalikan()
        rec.catatan_pengembalian = "Hitung ulang ayam fillet"
        rec.action_kembalikan()
        self.assertEqual(rec.status, "dikembalikan")
        rec.with_user(self.ujang).action_ke_draf()
        self.assertEqual(rec.status, "draf")

    def test_validasi_mengubah_stok(self):
        awal = self.ayam.qty_available
        rec, _line = self._ajukan(kurang=0.5)
        rec.with_user(self.bayu).action_validasi()
        self.assertEqual(rec.status, "tervalidasi")
        self.assertEqual(rec.validator_id, self.bayu)
        self.ayam.invalidate_recordset(["qty_available"])
        self.assertAlmostEqual(self.ayam.qty_available, awal - 0.5)
        move = self.env["stock.move"].search([("product_id", "=", self.ayam.id), ("is_inventory", "=", True)],
                                             order="id desc", limit=1)
        self.assertIn("Stock Opname", move.reference)

    # --- R-09: angka M4, penguncian backend, validasi tepat sekali, laporan Owner ------------------------------

    def test_selisih_m4_rp14200_dan_laporan_owner(self):
        ref = self.env.ref
        rec = self.Opname.with_user(self.ujang).create({})
        rec.line_ids.with_user(self.ujang).write({"sudah_dihitung": True})
        kurang = {ref("unlimited_billiard.b03"): 2, ref("unlimited_billiard.b10"): 0.3, ref("unlimited_billiard.b11"): 20}
        for line in rec.line_ids.filtered(lambda l: l.bahan_id in kurang):
            line.jumlah_fisik = line.stok_sistem - kurang[line.bahan_id]
        selisih = {l.bahan_id: l.selisih_rupiah for l in rec.line_ids.filtered("is_berbeda")}
        self.assertEqual(sorted(round(v) for v in selisih.values()), [-5400, -4400, -4400])
        self.assertEqual(rec.nilai_selisih_absolut, 14200)
        rec.action_ajukan()
        rec.with_user(self.bayu).action_validasi()
        laporan = self.env["ub.laporan.selisih.opname"].with_user(self.env.ref("unlimited_billiard.user_hendra"))             .search([("tanggal", "=", rec.tanggal), ("status", "=", "tervalidasi")])  # opname_id khusus Manajer
        self.assertEqual(len(laporan), 3)
        self.assertEqual(sum(laporan.mapped("selisih_absolut")), 14200)
        self.assertNotIn("stok_sistem", laporan._fields, "Owner tidak melihat stok sistem")

    def test_terkunci_setelah_diajukan_dan_validasi_sekali(self):
        rec, line = self._ajukan()
        with self.assertRaises(UserError):
            line.with_user(self.ujang).jumlah_fisik = 1
        with self.assertRaises(UserError):
            line.with_user(self.ujang).unlink()
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).write({"tanggal": "2026-01-01"})
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).unlink()
        rec.with_user(self.bayu).action_validasi()
        awal = self.ayam.qty_available
        with self.assertRaises(UserError):
            rec.with_user(self.bayu).action_validasi()
        self.ayam.invalidate_recordset(["qty_available"])
        self.assertEqual(self.ayam.qty_available, awal)

    def test_stok_sistem_tidak_bisa_dipalsukan(self):
        rec = self.Opname.with_user(self.ujang).create({})
        with self.assertRaises(UserError):
            rec.line_ids[0].with_user(self.ujang).stok_sistem = 999
        with self.assertRaises(UserError):
            rec.with_user(self.ujang).write({"status": "tervalidasi"})
        with self.assertRaises(AccessError):
            self.Opname.with_user(self.env.ref("unlimited_billiard.user_rina")).create({})

    # --- G1 (UC-14 langkah 9–10): bahan wajib ditandai Dihitung sebelum diajukan -------------------------------

    def test_ajukan_ditolak_bila_ada_bahan_belum_dihitung(self):
        awal = self.ayam.qty_available
        rec = self.Opname.with_user(self.ujang).create({})
        (rec.line_ids - rec.line_ids.filtered(lambda l: l.bahan_id == self.ayam)).write({"sudah_dihitung": True})
        with self.assertRaisesRegex(UserError, self.ayam.name):
            rec.action_ajukan()
        self.assertEqual(rec.status, "draf")
        self.assertEqual(rec.jumlah_belum_dihitung, 1)
        self.ayam.invalidate_recordset(["qty_available"])
        self.assertEqual(self.ayam.qty_available, awal)

    def test_isi_jumlah_fisik_menandai_dihitung(self):
        rec = self.Opname.with_user(self.ujang).create({})
        self.assertFalse(any(rec.line_ids.mapped("sudah_dihitung")), "baris baru belum Dihitung")
        line = rec.line_ids.filtered(lambda l: l.bahan_id == self.ayam)
        line.jumlah_fisik = line.stok_sistem - 1
        self.assertTrue(line.sudah_dihitung)
        rec.action_segarkan()
        self.assertTrue(line.sudah_dihitung, "Segarkan tidak mereset hasil hitung")

    def test_penanda_dihitung_terkunci_setelah_diajukan(self):
        rec, line = self._ajukan()
        with self.assertRaises(UserError):
            line.with_user(self.ujang).sudah_dihitung = False

    def test_tandai_semua_dihitung_tercatat(self):
        rec = self.Opname.with_user(self.ujang).create({})
        line = rec.line_ids.filtered(lambda l: l.bahan_id == self.ayam)
        line.jumlah_fisik = line.stok_sistem - 1
        jumlah = len(rec.line_ids) - 1
        rec.action_tandai_semua_dihitung()
        self.assertEqual(rec.jumlah_belum_dihitung, 0)
        self.assertEqual(line.jumlah_fisik, line.stok_sistem - 1, "hasil hitung yang sudah diisi tidak berubah")
        pesan = rec.message_ids.filtered(lambda m: "Tandai Semua Dihitung" in (m.body or ""))
        self.assertEqual(len(pesan), 1)
        self.assertIn(str(jumlah), pesan.body)
        rec.action_ajukan()
        self.assertEqual(rec.status, "menunggu_validasi")
        with self.assertRaises(UserError):
            rec.action_tandai_semua_dihitung()
        with self.assertRaises(AccessError):
            self.Opname.with_user(self.env.ref("unlimited_billiard.user_rina")).browse(rec.id).action_tandai_semua_dihitung()

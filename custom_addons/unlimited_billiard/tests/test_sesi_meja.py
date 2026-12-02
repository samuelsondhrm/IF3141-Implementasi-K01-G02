from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger
from freezegun import freeze_time

from .common import buat_pesanan_pos, data_pesanan, kirim_pesanan


def wib(jam, menit=0):
    """Waktu WIB 17 Nov 2026 sebagai datetime UTC naif (WIB = UTC+7)."""
    return datetime(2026, 11, 17, jam, menit) - timedelta(hours=7)


class TestSesiMeja(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Sesi = cls.env["ub.sesi.meja"]
        cls.Sesi.search([("status", "!=", "selesai")]).status = "selesai"  # sisa sesi dari DB yang sedang dipakai
        cls.meja = cls.env.ref("unlimited_billiard.meja_03")
        cls.andi = cls.env.ref("unlimited_billiard.pelanggan_andi")  # member aktif
        cls.rizky = cls.env.ref("unlimited_billiard.pelanggan_rizky")  # bukan member

    def _sesi(self, mulai, selesai, partner=None, **vals):
        rec = self.Sesi.create({"meja_id": self.meja.id, "jam_mulai": mulai,
                                "partner_id": (partner or self.rizky).id, **vals})
        rec.write({"jam_selesai": selesai, "status": "selesai"})
        return rec

    def test_tolak_meja_terpakai(self):
        self.Sesi.create({"meja_id": self.meja.id})
        with self.assertRaises(ValidationError):
            self.Sesi.create({"meja_id": self.meja.id})

    def test_open_table_95_menit(self):
        rec = self._sesi(wib(15), wib(16, 35))
        self.assertEqual(rec.durasi_menit, 95)
        self.assertEqual(rec.pricelist_id, self.env.ref("unlimited_billiard.pricelist_reguler"))
        self.assertEqual(rec.biaya_sewa, round(95 * 37000 / 60))

    def test_durasi_tetap_lewat_10_menit(self):
        rec = self._sesi(wib(15), wib(17, 10), jenis_tarif="durasi_tetap", durasi_dipesan=2)
        self.assertEqual(rec.biaya_sewa, round(130 * 37000 / 60))
        pulang_cepat = self._sesi(wib(20), wib(21), jenis_tarif="durasi_tetap", durasi_dipesan=2)
        self.assertEqual(pulang_cepat.biaya_sewa, 74000)

    def test_early_time(self):
        rec = self._sesi(wib(11), wib(12))
        self.assertEqual(rec.pricelist_id, self.env.ref("unlimited_billiard.pricelist_early_time"))
        self.assertEqual(rec.biaya_sewa, 22000)

    def test_lintas_batas_dipecah_per_segmen(self):
        # 13.00–14.30 Early Time (90 menit) + 14.30–15.00 Reguler (30 menit)
        rec = self._sesi(wib(13), wib(15))
        self.assertEqual(rec.biaya_sewa, 33000 + 18500)

    def test_member_sebelum_dan_sesudah_19(self):
        self.assertEqual(self._sesi(wib(17), wib(18), self.andi).biaya_sewa, 0)
        # 18.00–19.00 gratis + 19.00–20.00 Member Malam (Reguler − 20%)
        rec = self._sesi(wib(18), wib(20), self.andi)
        self.assertTrue(rec.is_member)
        self.assertEqual(rec.biaya_sewa, 29600)

    def test_cron_melewati_batas(self):
        rec = self.Sesi.create({"meja_id": self.meja.id, "jenis_tarif": "durasi_tetap", "durasi_dipesan": 1,
                                "jam_mulai": fields.Datetime.now() - timedelta(hours=2)})
        self.Sesi._cron_melewati_batas()
        self.assertEqual(rec.status, "melewati_batas")
        rec.action_selesai()
        self.assertEqual(rec.status, "selesai")
        self.assertEqual(rec.ditutup_oleh, self.env.user)

    def test_rpc_pos_transfer_dan_selesai(self):
        """Opsi A: sesi mengikuti pesanan saat di-Transfer, lalu baris Sewa Meja dikembalikan ke POS."""
        ref = "Order 00001-001-0001"
        data = self.Sesi.pos_mulai(self.meja.id, ref, self.rizky.id)
        self.assertEqual(data["status"], "berjalan")
        meja_baru = self.env.ref("unlimited_billiard.meja_07")
        self.assertEqual(self.Sesi.pos_status(ref, meja_baru.id)["id"], data["id"])
        sesi = self.Sesi.browse(data["id"])
        sesi.jam_mulai = fields.Datetime.now() - timedelta(minutes=30)
        hasil = sesi.pos_selesai(meja_baru.id, ref)
        self.assertEqual(sesi.meja_id, meja_baru)
        self.assertEqual(sesi.status, "selesai")
        self.assertEqual(hasil["product_id"], self.env.ref("unlimited_billiard.sewa_meja").id)
        self.assertEqual(hasil["biaya_sewa"], sesi.biaya_sewa)
        self.assertGreater(hasil["biaya_sewa"], 0)
        self.assertIn("Meja 07", hasil["keterangan"])
        # Sesi selesai tetap dilaporkan sampai baris sewanya masuk pesanan (retry aman, R-08).
        self.assertEqual(self.Sesi.pos_status(ref, meja_baru.id)["status"], "selesai")
        self.assertFalse(self.Sesi.pos_status_meja().get(meja_baru.id), "denah: meja sudah tidak berjalan")

    def test_sesi_terkait_pesanan_pos(self):
        data = self.Sesi.pos_mulai(self.meja.id, "Order ub-test-0001")
        order = buat_pesanan_pos(self.env, [(self.env.ref("unlimited_billiard.m09"), 1)], draft=True,
                                 uid="ub-test-0001")
        self.assertEqual(self.Sesi.browse(data["id"]).pos_order_id, order)

    def test_status_meja_untuk_denah(self):
        self.assertEqual(self.Sesi.pos_status_meja(), {})
        data = self.Sesi.pos_mulai(self.meja.id, "Order ub-denah-0001")
        status = self.Sesi.pos_status_meja()
        self.assertEqual(status[self.meja.id]["id"], data["id"])
        self.assertEqual(status[self.meja.id]["status"], "berjalan")
        self.Sesi.browse(data["id"]).action_selesai()
        self.assertEqual(self.Sesi.pos_status_meja(), {})

    # --- R-08: tarif historis, retry, syarat bayar, otorisasi ---------------------------------------------------

    def test_tarif_historis_tidak_berubah_saat_pricelist_diubah(self):
        rec = self._sesi(wib(13), wib(15))
        self.assertEqual(len(rec.segmen_ids), 2)
        self.assertEqual(rec.segmen_ids.mapped("tarif_per_jam"), [22000, 37000])
        self.env.ref("unlimited_billiard.pricelist_early_time").item_ids.fixed_price = 30000
        rec.invalidate_recordset(["biaya_sewa"])
        self.assertEqual(rec.biaya_sewa, 33000 + 18500)

    def test_lintas_tengah_malam(self):
        rec = self._sesi(wib(23), wib(23) + timedelta(hours=2))
        self.assertEqual(len(rec.segmen_ids), 2, "dipecah di 00.00 WIB")
        self.assertEqual(rec.biaya_sewa, 74000)

    def test_retry_selesai_idempoten_dan_tagih_setelah_putus(self):
        ref = "Order ub-retry-0001"
        data = self.Sesi.pos_mulai(self.meja.id, ref, self.rizky.id)
        sesi = self.Sesi.browse(data["id"])
        sesi.jam_mulai = fields.Datetime.now() - timedelta(minutes=30)
        pertama = sesi.pos_selesai(self.meja.id, ref)
        kedua = sesi.pos_selesai(self.meja.id, ref)  # koneksi putus setelah server menutup sesi
        self.assertEqual(pertama, kedua)
        status = self.Sesi.pos_status(ref, self.meja.id)
        self.assertEqual((status["id"], status["status"], status["belum_ditagih"]), (sesi.id, "selesai", True))
        self.assertIn("/jam", pertama["keterangan"], "rincian segmen tarif tercetak di setruk")
        with self.assertRaises(UserError):
            sesi.pos_selesai(self.meja.id, "Order pesanan-lain")

    def test_fallback_meja_hanya_sesi_tanpa_referensi(self):
        self.Sesi.pos_mulai(self.meja.id, "Order ub-pemilik-0001")
        self.assertFalse(self.Sesi.pos_status("Order pesanan-lain", self.meja.id),
                         "pesanan lain di meja yang sama tidak bisa mengambil sesi milik pesanan lain")

    def test_sesi_yatim_diikutkan_ke_pesanan_baru(self):
        """D2: Mulai Sesi lalu kembali ke denah tanpa butir; pesanan baru di meja itu memakai sesi yang sama
        (jam mulai tetap), sedangkan meja dengan pesanan berisi butir tetap menolak sesi kedua."""
        env_rina = self.env(user=self.env.ref("unlimited_billiard.user_rina"))
        Sesi = env_rina["ub.sesi.meja"]
        lama = Sesi.pos_mulai(self.meja.id, "Order ub-yatim-0001", self.rizky.id)
        baru = Sesi.pos_mulai(self.meja.id, "Order ub-yatim-0002")
        self.assertEqual(baru["id"], lama["id"])
        self.assertEqual(baru["partner_id"], self.rizky.id, "pelanggan dikembalikan ke pesanan baru")
        sesi = Sesi.browse(baru["id"])
        self.assertEqual((sesi.pos_reference, sesi.status, fields.Datetime.to_string(sesi.jam_mulai)),
                         ("Order ub-yatim-0002", "berjalan", lama["jam_mulai"]))
        self.assertEqual(Sesi.pos_status("Order ub-yatim-0002", self.meja.id)["id"], sesi.id)
        order = buat_pesanan_pos(env_rina, [(self.env.ref("unlimited_billiard.m09"), 1)], draft=True,
                                 uid="ub-yatim-0002")
        self.assertEqual(sesi.pos_order_id, order)
        with self.assertRaises(ValidationError):
            Sesi.pos_mulai(self.meja.id, "Order ub-yatim-0003")
        self.assertEqual(sesi.pos_reference, "Order ub-yatim-0002")

    def _bayar_dengan_sesi(self, uid, sesi=None, harga=None, tambah=()):
        baris = list(tambah)
        if sesi:
            baris.append((self.env.ref("unlimited_billiard.sewa_meja"), 1,
                          {"price_unit": sesi.biaya_sewa if harga is None else harga, "ub_sesi_meja_id": sesi.id}))
        baris.append((self.env.ref("unlimited_billiard.m09"), 1))
        return kirim_pesanan(self.env, data_pesanan(self.env, baris, uid=uid), draft=False)

    def _gagal(self, aksi):
        with self.assertRaises(UserError), mute_logger("odoo.addons.point_of_sale.models.pos_order"):
            with self.env.cr.savepoint():
                aksi()

    def test_pembayaran_tidak_sah_bila_syarat_sesi_belum_terpenuhi(self):
        self.Sesi.pos_mulai(self.meja.id, "Order ub-bayar-0001")
        self._gagal(lambda: self._bayar_dengan_sesi("ub-bayar-0001"))  # sesi masih berjalan
        sesi = self.Sesi.search([("pos_reference", "=", "Order ub-bayar-0001")])
        sesi.write({"jam_mulai": wib(15), "jam_selesai": wib(16), "status": "selesai"})
        self._gagal(lambda: self._bayar_dengan_sesi("ub-bayar-0001"))  # sewa belum ditagih
        self._gagal(lambda: self._bayar_dengan_sesi("ub-bayar-0001", sesi, harga=1000))  # harga sewa diubah
        sewa = self.env.ref("unlimited_billiard.sewa_meja")
        self._gagal(lambda: self._bayar_dengan_sesi("ub-bayar-0001", sesi, tambah=[
            (sewa, 1, {"price_unit": sesi.biaya_sewa, "ub_sesi_meja_id": sesi.id})]))  # sewa ditagih dua kali
        order = self._bayar_dengan_sesi("ub-bayar-0001", sesi)
        self.assertEqual(order.state, "paid")
        self.assertFalse(sesi.belum_ditagih)
        self.assertFalse(self.Sesi.pos_status_meja(), "meja kosong setelah pembayaran sah")

    def test_jam_dan_harga_hanya_diubah_manajer(self):
        rina = self.env.ref("unlimited_billiard.user_rina")
        bayu = self.env.ref("unlimited_billiard.user_bayu")
        sesi = self.Sesi.with_user(rina).browse(self.Sesi.with_user(rina).pos_mulai(self.meja.id, "Order ub-jam-1")["id"])
        with self.assertRaises(UserError):
            sesi.write({"jam_mulai": fields.Datetime.now() - timedelta(hours=3)})
        with self.assertRaises(UserError):
            self.Sesi.with_user(rina).create({"meja_id": self.env.ref("unlimited_billiard.meja_04").id,
                                              "jam_mulai": wib(8)})
        sesi.with_user(bayu).write({"jam_mulai": fields.Datetime.now() - timedelta(hours=1)})
        self.env.flush_all()
        self.env.cr.precommit.run()  # jejak tracking chatter dibuat saat commit
        self.assertTrue(sesi.sudo().message_ids.tracking_value_ids.filtered(lambda t: t.field_id.name == "jam_mulai"))
        sesi.with_user(rina).action_selesai()
        with self.assertRaises(UserError):
            sesi.with_user(bayu).write({"partner_id": self.andi.id})
        with self.assertRaises(AccessError):
            self.env.ref("unlimited_billiard.pricelist_reguler").item_ids.with_user(rina).write({"fixed_price": 1})

    def test_satu_sesi_aktif_per_meja_dijaga_index(self):
        self.env.cr.execute("SELECT 1 FROM pg_indexes WHERE indexname = 'ub_sesi_meja_aktif_unik'")
        self.assertTrue(self.env.cr.fetchone())

    # --- G6 (UC-09 langkah 8): rincian periode tarif sebelum konfirmasi tutup sesi ------------------------------

    def test_rincian_segmen_sesi_selesai(self):
        rec = self._sesi(wib(13, 30), wib(15, 30)).with_context(tz="Asia/Jakarta")
        rincian = rec._pos_data()["rincian"]
        self.assertEqual([(r["mulai"], r["selesai"], r["tarif"], r["menit"], r["biaya"]) for r in rincian],
                         [("13:30", "14:30", "Early Time", 60, 22000), ("14:30", "15:30", "Reguler", 60, 37000)])
        self.assertEqual(sum(r["biaya"] for r in rincian), rec.biaya_sewa)

    def test_rincian_segmen_sesi_berjalan(self):
        with freeze_time(wib(15, 30)):
            rec = self.Sesi.create({"meja_id": self.meja.id, "jam_mulai": wib(13, 30), "partner_id": self.rizky.id})
            data = rec._pos_data()
        self.assertEqual(data["status"], "berjalan")
        self.assertEqual(len(data["rincian"]), 2)
        self.assertEqual(sum(r["biaya"] for r in data["rincian"]), data["biaya_sewa"])
        self.assertEqual(data["biaya_sewa"], 59000)

    def test_rincian_durasi_tetap(self):
        rec = self._sesi(wib(15), wib(16), jenis_tarif="durasi_tetap", durasi_dipesan=2)
        data = rec._pos_data()
        self.assertEqual((data["durasi_menit"], data["menit_ditagih"]), (60, 120))

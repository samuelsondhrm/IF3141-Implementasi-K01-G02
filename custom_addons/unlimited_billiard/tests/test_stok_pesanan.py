from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

from .common import data_pesanan, kirim_pesanan, stok


class TestStokPesanan(TransactionCase):
    """R-02 / FR-03 (M4 hlm. 174-176): stok terpotong saat Simpan, tepat sekali per butir."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina = ref("unlimited_billiard.user_rina")
        cls.kopi_susu, cls.kentang_goreng = ref("unlimited_billiard.m07"), ref("unlimited_billiard.m04")
        cls.air, cls.es_jeruk = ref("unlimited_billiard.m11"), ref("unlimited_billiard.m10")
        cls.kopi, cls.susu = ref("unlimited_billiard.b11"), ref("unlimited_billiard.b12")
        cls.kentang, cls.jeruk = ref("unlimited_billiard.b05"), ref("unlimited_billiard.b16")
        cls.env = cls.env(user=cls.rina)  # transaksi dilakukan Admin, bukan superuser

    def _simpan(self, baris, uid="uji-stok-001", bayar=False):
        data = data_pesanan(self.env, baris, uid=uid, bayar=bayar)
        return kirim_pesanan(self.env, data, draft=not bayar), data

    def test_simpan_memotong_sebelum_order(self):
        """2 Kopi Susu Gula Aren + 1 Kentang Goreng + 1 Air Mineral: 2.000→1.964 g, 1.800→1.500 ml, 2,5→2,35 kg."""
        self.assertEqual((stok(self.kopi), stok(self.susu), stok(self.kentang)), (2000, 1800, 2.5))
        air_awal = stok(self.air)
        order, _data = self._simpan([(self.kopi_susu, 2), (self.kentang_goreng, 1), (self.air, 1)])
        self.assertEqual(order.state, "draft")
        self.assertEqual(stok(self.kopi), 1964)
        self.assertEqual(stok(self.susu), 1500)
        self.assertAlmostEqual(stok(self.kentang), 2.35)
        self.assertEqual(stok(self.air), air_awal - 1)
        # Setiap butir punya mutasi dengan stock move sah yang merujuk pesanan + uuid baris.
        self.assertEqual(len(order.ub_mutasi_ids), 3)
        for mutasi in order.ub_mutasi_ids:
            self.assertEqual(mutasi.picking_id.state, "done")
            self.assertIn(mutasi.item_id.line_uuid, mutasi.picking_id.origin)
        komponen = order.ub_mutasi_ids.filtered(lambda m: m.product_id == self.kopi_susu).picking_id.move_ids
        self.assertEqual(sorted(komponen.product_id.mapped("name")),
                         sorted(["Kopi bubuk espresso blend", "Susu UHT full cream", "Gula aren cair", "Es batu"]))

    def test_replay_order_dan_bayar_tidak_memotong_ulang(self):
        order, data = self._simpan([(self.kopi_susu, 2)])
        kirim_pesanan(self.env, data, draft=True)  # payload sama dikirim ulang (retry/sinkron otomatis)
        self.env["pos.order"].ub_simpan_pesanan(data)  # tombol Simpan ditekan lagi
        self.assertEqual(stok(self.kopi), 1964)
        tunai = self.env.ref("unlimited_billiard.pm_tunai")
        data.update(amount_paid=data["amount_total"], statement_ids=[(0, 0, {
            "amount": data["amount_total"], "name": data["date_order"], "payment_method_id": tunai.id})])
        paid = kirim_pesanan(self.env, data, draft=False)
        self.assertEqual(paid, order)
        self.assertEqual(paid.state, "paid")
        self.assertEqual(stok(self.kopi), 1964)
        self.assertEqual(len(paid.picking_ids), 1, "tidak ada picking bawaan kedua saat lunas")
        self.assertFalse(kirim_pesanan(self.env, data, draft=False) - paid, "pesanan lunas tidak diproses ulang")
        self.assertEqual(stok(self.kopi), 1964)

    def test_tambah_dan_kurangi_qty_sesuai_selisih(self):
        order, data = self._simpan([(self.kopi_susu, 2, {"uuid": "baris-kopi"})])
        data["lines"][0][2].update(qty=3, price_subtotal=60000, price_subtotal_incl=60000)
        kirim_pesanan(self.env, data, draft=True)
        self.assertEqual(stok(self.kopi), 2000 - 54)
        data["lines"][0][2].update(qty=1, price_subtotal=20000, price_subtotal_incl=20000)
        kirim_pesanan(self.env, data, draft=True)
        self.assertEqual(stok(self.kopi), 2000 - 18)
        self.assertEqual(stok(self.susu), 1800 - 150)
        self.assertEqual(order.ub_mutasi_ids.mapped("jenis").count("kembali"), 1)
        self.assertEqual(order.ub_item_ids.qty_dipotong, 1)

    def test_dua_baris_menu_sama_terpisah(self):
        order, _data = self._simpan([(self.kopi_susu, 1, {"uuid": "a"}), (self.kopi_susu, 1, {"uuid": "b"})])
        self.assertEqual(len(order.ub_item_ids), 2)
        self.assertEqual(stok(self.kopi), 1964)

    def test_es_jeruk_batal_sebelum_olah_bahan_kembali(self):
        self.assertEqual(stok(self.jeruk), 30)
        order, data = self._simpan([(self.es_jeruk, 1, {"uuid": "jeruk-1"})], uid="uji-jeruk-01")
        self.assertEqual(stok(self.jeruk), 28)
        data["lines"] = []
        kirim_pesanan(self.env, data, draft=True)
        self.assertEqual(stok(self.jeruk), 30)
        kembali = order.ub_mutasi_ids.filtered(lambda m: m.jenis == "kembali")
        self.assertEqual(kembali.user_id, self.rina)
        self.assertTrue(kembali.alasan)

    def test_es_jeruk_batal_setelah_olah_bahan_tidak_kembali(self):
        order, data = self._simpan([(self.es_jeruk, 1, {"uuid": "jeruk-2"})], uid="uji-jeruk-02")
        order.ub_item_ids.sudo()._tambah_diolah(1)  # Kitchen mengonfirmasi olah (lihat test_kitchen_ticket)
        data["lines"] = []
        kirim_pesanan(self.env, data, draft=True)
        self.assertEqual(stok(self.jeruk), 28)
        self.assertEqual(order.ub_mutasi_ids.mapped("jenis"), ["batal_diolah", "potong"])

    def test_bayar_tanpa_simpan_memotong_sekali(self):
        order, _data = self._simpan([(self.kopi_susu, 2), (self.env.ref("unlimited_billiard.parkir_motor"), 1)],
                                    uid="uji-stok-lgs", bayar=True)
        self.assertEqual(order.state, "paid")
        self.assertEqual(stok(self.kopi), 1964)
        self.assertEqual(len(order.ub_item_ids), 1, "parkir (jasa) bukan konsumsi bahan")

    def test_pesanan_draf_dihapus_bahan_kembali_dan_jejak_tetap(self):
        order, _data = self._simpan([(self.kopi_susu, 2)], uid="uji-hapus-01")
        self.env["pos.order"].remove_from_ui([order.id])
        self.assertEqual(order.state, "cancel")
        self.assertEqual(stok(self.kopi), 2000)
        self.assertEqual(len(order.ub_mutasi_ids), 2)

    def test_mutasi_gagal_simpan_gagal(self):
        with patch.object(type(self.env["pos.order"]), "_ub_buat_picking", side_effect=UserError("gagal")):
            with self.assertRaises(UserError), mute_logger("odoo.addons.point_of_sale.models.pos_order"):
                with self.env.cr.savepoint():
                    self._simpan([(self.kopi_susu, 2)], uid="uji-gagal-01")
        self.assertFalse(self.env["pos.order"].search([("pos_reference", "=", "Order uji-gagal-01")]))
        self.assertEqual(stok(self.kopi), 2000)

    def test_butir_unik_per_pesanan(self):
        order, _data = self._simpan([(self.kopi_susu, 1, {"uuid": "dup"})], uid="uji-unik-01")
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            self.env["ub.item.pesanan"].sudo().create({"order_id": order.id, "line_uuid": "dup",
                                                       "product_id": self.kopi_susu.id})
            self.env.flush_all()

    def test_menu_nonaktif_dan_harga_tidak_sah_ditolak(self):
        with self.assertRaises(UserError):
            self._simpan([(self.env.ref("unlimited_billiard.m05"), 1)], uid="uji-menu-off")
        with self.assertRaises(UserError):
            self._simpan([(self.kopi_susu, 1, {"price_unit": 1000})], uid="uji-harga-01")
        bayu = self.env.ref("unlimited_billiard.user_bayu")
        data = data_pesanan(self.env(user=bayu), [(self.kopi_susu, 1, {"price_unit": 15000, "ub_alasan_harga": "Uji harga"})],
                            uid="uji-harga-02",
                            bayar=False)
        self.assertTrue(kirim_pesanan(self.env(user=bayu), data, draft=True), "Manajer boleh mengubah harga")

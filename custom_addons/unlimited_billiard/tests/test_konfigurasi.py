from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase

from .common import buat_pesanan_pos


class TestKonfigurasi(TransactionCase):
    """FR-07 UC-19/20. test_v1_stok_dipotong_saat_lunas (D-04 lama) diganti kontrak R-02 di test_stok_pesanan."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rina = cls.env.ref("unlimited_billiard.user_rina")
        cls.bayu = cls.env.ref("unlimited_billiard.user_bayu")
        cls.ujang = cls.env.ref("unlimited_billiard.user_ujang")
        cls.hendra = cls.env.ref("unlimited_billiard.user_hendra")

    def _po(self, user, harga=1000, qty=1):
        return self.env["purchase.order"].with_user(user).create({
            "partner_id": self.env.ref("unlimited_billiard.s01").id,
            "order_line": [Command.create({"product_id": self.env.ref("unlimited_billiard.b15").id,
                                           "product_qty": qty, "price_unit": harga})],
        })

    def test_semua_po_butuh_persetujuan(self):
        po = self._po(self.rina)
        po.button_confirm()
        self.assertEqual(po.state, "to approve")

    def test_po_rp50000_disetujui_manajer_bukan_admin(self):
        po = self._po(self.rina, harga=50000)
        po.button_confirm()
        self.assertEqual(po.amount_total, 50000)
        with self.assertRaises(UserError):
            po.button_approve()  # Admin menyetujui PO-nya sendiri
        self.assertEqual(po.state, "to approve")
        po.with_user(self.bayu).button_approve()
        self.assertEqual(po.state, "purchase")

    def test_tolak_po_wajib_alasan_kembali_draf(self):
        po = self._po(self.rina)
        po.button_confirm()
        with self.assertRaises(UserError):
            po.with_user(self.bayu).action_ub_tolak()
        with self.assertRaises(AccessError):
            po.with_user(self.rina).action_ub_tolak()
        po.with_user(self.bayu).ub_alasan_tolak = "Harga gula di atas acuan"
        po.with_user(self.bayu).action_ub_tolak()
        self.assertEqual(po.state, "draft")
        self.assertIn("Harga gula di atas acuan", po.message_ids[0].body)

    def test_kitchen_tidak_membuat_atau_menyetujui_po(self):
        with self.assertRaises(AccessError):
            self._po(self.ujang)
        orderpoint = self.env.ref("unlimited_billiard.orderpoint_b15")
        with self.assertRaises(AccessError):
            orderpoint.with_user(self.ujang).action_replenish()
        with self.assertRaises(AccessError):
            orderpoint.with_user(self.ujang).write({"product_min_qty": 1})

    def test_tombol_order_once_hanya_untuk_admin(self):
        """FR-06: tombol Order Once tersembunyi untuk Kitchen; pesan tolak tidak menyebut peran tertentu."""
        Orderpoint = self.env["stock.warehouse.orderpoint"]
        view = self.env.ref("stock.view_warehouse_orderpoint_tree_editable").id
        arch = lambda user: Orderpoint.with_user(user).get_views([(view, "list")])["views"]["list"]["arch"]
        self.assertNotIn("action_replenish", arch(self.ujang))
        self.assertIn('name="action_replenish"', arch(self.rina))
        self.assertNotIn("action_replenish_auto", arch(self.rina))
        self.assertIn("action_replenish_auto", arch(self.bayu))
        for user in (self.ujang, self.hendra):
            with self.assertRaises(AccessError) as err:
                self.env.ref("unlimited_billiard.orderpoint_b15").with_user(user).action_replenish()
            self.assertNotIn("Kitchen", str(err.exception))

    def test_harga_acuan_pemasok_di_rfq(self):
        """R-14 / FR-07: harga beli acuan (product.supplierinfo) terisi otomatis di draf PO Admin."""
        po = self.env["purchase.order"].with_user(self.rina).create({
            "partner_id": self.env.ref("unlimited_billiard.s04").id,
            "order_line": [Command.create({"product_id": self.env.ref("unlimited_billiard.b12").id, "product_qty": 6000})],
        })
        self.assertEqual(po.order_line.price_unit, 20)

    def test_peringatan_stok_minimum_muncul_dan_hilang(self):
        """R-11 / FR-06: Air Mineral min 24; mutasi Simpan Pesanan (R-02) memicu dan menghapus kebutuhan pesan."""
        air = self.env.ref("unlimited_billiard.m11")
        orderpoint = self.env.ref("unlimited_billiard.orderpoint_m11")
        self.assertFalse(orderpoint.qty_to_order)
        order = buat_pesanan_pos(self.env(user=self.rina), [(air, 25)], draft=True, uid="uji-replenish")
        orderpoint.invalidate_recordset()
        self.assertGreater(orderpoint.qty_to_order, 0, "stok 23 < minimum 24")
        self.assertTrue(orderpoint.with_user(self.ujang).read(["qty_to_order"]), "Kitchen tetap bisa memantau")
        self.env["pos.order"].with_user(self.rina).remove_from_ui([order.id])  # bahan kembali → peringatan hilang
        orderpoint.invalidate_recordset()
        self.assertFalse(orderpoint.qty_to_order)

    def test_order_once_admin_hanya_membuat_draf(self):
        orderpoint = self.env.ref("unlimited_billiard.orderpoint_b05")  # kentang 2,5 kg < minimum 3 kg
        orderpoint.with_user(self.rina).action_replenish()
        rfq = self.env["purchase.order.line"].search([("product_id", "=", orderpoint.product_id.id)],
                                                     order="id desc", limit=1).order_id
        self.assertEqual(rfq.state, "draft", "Order Once hanya membuat draf; tetap perlu persetujuan Manajer")
        self.assertTrue(orderpoint.exists(), "aturan stok minimum tidak ikut terhapus")

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase


class TestKonfigurasi(TransactionCase):
    """FR-07 UC-19/20. test_v1_stok_dipotong_saat_lunas (D-04 lama) diganti kontrak R-02 di test_stok_pesanan."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rina = cls.env.ref("unlimited_billiard.user_rina")
        cls.bayu = cls.env.ref("unlimited_billiard.user_bayu")
        cls.ujang = cls.env.ref("unlimited_billiard.user_ujang")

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

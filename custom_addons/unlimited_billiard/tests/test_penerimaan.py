from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form
from odoo.tests.common import TransactionCase

from .common import buat_pesanan_pos, stok


class TestPenerimaan(TransactionCase):
    """R-04 / FR-07 UC-21/22: Kitchen catat jumlah, Admin cocokkan faktur; stok & AVCO berubah sekali saat valid."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina, cls.bayu, cls.ujang = ref("unlimited_billiard.user_rina"), ref("unlimited_billiard.user_bayu"), \
            ref("unlimited_billiard.user_ujang")
        cls.susu = ref("unlimited_billiard.b12")
        # FR-03: 2 Kopi Susu disimpan dulu sehingga susu 1.800 → 1.500 ml (urutan skenario M4).
        buat_pesanan_pos(cls.env(user=cls.rina), [(ref("unlimited_billiard.m07"), 2)], draft=True)

    def _po(self, harga=20, qty=6000):
        po = self.env["purchase.order"].with_user(self.rina).create({
            "partner_id": self.env.ref("unlimited_billiard.s04").id,
            "order_line": [Command.create({"product_id": self.susu.id, "product_qty": qty, "price_unit": harga})],
        })
        po.button_confirm()
        po.with_user(self.bayu).button_approve()
        return po

    def _catat_kitchen(self, receipt, qty):
        receipt.with_user(self.ujang).move_ids.quantity = qty

    def _faktur(self, receipt, qty, harga, nomor="INV/SEJAHTERA/2026/001"):
        receipt = receipt.with_user(self.rina)
        receipt.ub_no_faktur = nomor
        receipt.move_ids.write({"ub_qty_faktur": qty, "ub_harga_faktur": harga})

    def _validasi_backorder(self, receipt, buat_backorder=True):
        res = receipt.with_user(self.rina).button_validate()
        self.assertIsInstance(res, dict, "penerimaan sebagian memunculkan wizard backorder")
        wizard = Form(self.env[res["res_model"]].with_user(self.rina).with_context(res["context"])).save()
        (wizard.process if buat_backorder else wizard.process_cancel_backorder)()

    def test_susu_1500_5500_7500(self):
        self.assertEqual(stok(self.susu), 1500)
        po = self._po()
        receipt = po.picking_ids
        self._catat_kitchen(receipt, 4000)
        self.assertEqual(stok(self.susu), 1500, "jumlah dicatat Kitchen belum mengubah stok")
        with self.assertRaises(AccessError):
            receipt.with_user(self.ujang).button_validate()
        with self.assertRaises(AccessError):
            receipt.with_user(self.ujang).ub_no_faktur = "X"
        self._faktur(receipt, 4000, 20)
        self._validasi_backorder(receipt)
        self.assertEqual(receipt.state, "done")
        self.assertEqual(receipt.ub_divalidasi_oleh, self.rina)
        self.assertEqual(stok(self.susu), 5500)
        self.assertEqual(po.receipt_status, "partial")
        with self.assertRaises(UserError):
            receipt.with_user(self.rina).button_validate()
        self.assertEqual(stok(self.susu), 5500, "validasi ulang tidak menambah stok")
        backorder = po.picking_ids - receipt
        self.assertEqual(backorder.move_ids.product_uom_qty, 2000)
        self._catat_kitchen(backorder, 2000)
        self._faktur(backorder, 2000, 20, "INV/SEJAHTERA/2026/002")
        backorder.with_user(self.rina).button_validate()
        self.assertEqual(stok(self.susu), 7500)
        self.assertEqual(po.receipt_status, "full")

    def test_faktur_tidak_cocok_ditolak_tanpa_perubahan(self):
        harga_awal = self.susu.standard_price
        receipt = self._po(harga=22).picking_ids
        self._catat_kitchen(receipt, 6000)
        with self.assertRaises(UserError):
            receipt.with_user(self.rina).button_validate()  # tanpa nomor faktur
        self._faktur(receipt, 5900, 22)
        with self.assertRaises(UserError):
            receipt.with_user(self.rina).button_validate()  # qty faktur ≠ diterima
        self._faktur(receipt, 6000, 21)
        with self.assertRaises(UserError):
            receipt.with_user(self.rina).button_validate()  # harga faktur ≠ PO
        self.assertEqual(stok(self.susu), 1500)
        self.assertEqual(self.susu.standard_price, harga_awal)
        self.assertNotEqual(receipt.state, "done")

    def test_harga_pokok_avco_saat_validasi(self):
        """Keputusan pemilik proyek: AVCO. (1.500 ml × Rp20 + 4.000 ml × Rp22) / 5.500 ml."""
        self.assertEqual(self.susu.categ_id.property_cost_method, "average")
        receipt = self._po(harga=22).picking_ids
        self._catat_kitchen(receipt, 4000)
        self._faktur(receipt, 4000, 22)
        self.assertEqual(self.susu.standard_price, 20, "harga pokok belum berubah sebelum validasi")
        self._validasi_backorder(receipt)
        self.assertAlmostEqual(self.susu.standard_price, (1500 * 20 + 4000 * 22) / 5500, places=2)

    def test_sisa_ditutup_tanpa_backorder(self):
        po = self._po()
        receipt = po.picking_ids
        self._catat_kitchen(receipt, 4000)
        self._faktur(receipt, 4000, 20)
        self._validasi_backorder(receipt, buat_backorder=False)
        self.assertEqual(po.picking_ids, receipt)
        self.assertEqual(stok(self.susu), 5500)
        self.assertEqual(po.receipt_status, "full")

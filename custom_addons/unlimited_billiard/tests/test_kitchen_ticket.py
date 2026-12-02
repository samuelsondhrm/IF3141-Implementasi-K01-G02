import base64
import io
import json

from PIL import Image

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import TransactionCase

from .common import buat_pesanan_pos, data_pesanan, stok


def jpeg_b64(warna="white"):
    out = io.BytesIO()
    Image.new("RGB", (200, 120), warna).save(out, format="JPEG")
    return base64.b64encode(out.getvalue()).decode()


def perubahan(order, jenis="baru"):
    return [{"line_uuid": l.uuid, "product_id": l.product_id.id, "name": l.full_product_name or l.product_id.name,
             "quantity": l.qty, "note": "", "jenis": jenis} for l in order.lines]


class TestTiketKitchen(TransactionCase):
    """R-03 / FR-02 UC-08: tiket tertaut ke pesanan & butir, retry aman, cetak ulang bertanda, olah terpisah."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina, cls.ujang, cls.hendra = ref("unlimited_billiard.user_rina"), ref("unlimited_billiard.user_ujang"), \
            ref("unlimited_billiard.user_hendra")
        cls.printer = ref("unlimited_billiard.printer_kitchen")
        cls.es_jeruk, cls.jeruk = ref("unlimited_billiard.m10"), ref("unlimited_billiard.b16")
        cls.Tiket = cls.env["ub.tiket.kitchen"].with_user(cls.rina)

    def _pesanan(self, uid="uji-tiket-01"):
        return buat_pesanan_pos(self.env(user=self.rina), [(self.es_jeruk, 1)], draft=True, uid=uid)

    def _kirim(self, order, jenis="baru"):
        info = self.Tiket.pos_buat_tiket(order.pos_reference, self.printer.id, perubahan(order, jenis), "Meja 03")
        return self.Tiket.browse(info["id"])

    def test_tiket_retry_dan_cetak_ulang_tidak_mengubah_stok(self):
        order = self._pesanan()
        sesudah_simpan = stok(self.jeruk)
        tiket = self._kirim(order)
        self.assertEqual((tiket.pos_order_id, tiket.status_kirim, tiket.status_olah),
                         (order, "belum_terkirim", "belum_diolah"))
        self.assertEqual(tiket.line_ids.line_uuid, order.lines.uuid)
        self.Tiket.pos_tandai_gagal(tiket.id)
        self.assertEqual(tiket.status_kirim, "gagal")
        self.assertEqual(self._kirim(order), tiket, "retry memakai tiket yang sama selama belum terkirim")
        self.assertEqual(tiket.percobaan, 2)
        tiket.sudo()._simpan_gambar(jpeg_b64())
        self.assertEqual(tiket.status_kirim, "terkirim")
        ulang = tiket.with_user(self.rina).action_cetak_ulang()
        cetak_ulang = self.Tiket.browse(ulang["res_id"])
        self.assertTrue(cetak_ulang.is_cetak_ulang)
        self.assertEqual(cetak_ulang.tiket_asal_id, tiket)
        self.assertIn("CETAK ULANG", cetak_ulang.gambar_id.name)
        self.assertGreater(Image.open(io.BytesIO(base64.b64decode(cetak_ulang.gambar))).height, 120,
                           "cap CETAK ULANG ditambahkan pada gambar tiket")
        self.assertEqual(stok(self.jeruk), sesudah_simpan, "kirim, retry, dan cetak ulang tidak memotong stok")
        self.assertEqual(len(order.ub_mutasi_ids), 1)

    def test_tambahan_dan_batal_jadi_tiket_terpisah(self):
        order = self._pesanan()
        awal = self._kirim(order)
        awal.sudo()._simpan_gambar(jpeg_b64())
        batal = self._kirim(order, "batal")
        self.assertNotEqual(batal, awal)
        self.assertEqual(batal.line_ids.jenis, "batal")
        self.assertEqual(batal.status_olah, "tidak_perlu")

    def test_batal_satu_satunya_butir_terkirim(self):
        """D14: Es Jeruk saja → Simpan + Order → baris dihapus → Simpan/Order: pesanan kosong tersimpan,
        bahan kembali, dan Kitchen menerima tiket batal."""
        env_rina = self.env(user=self.rina)
        awal = stok(self.jeruk)
        data = data_pesanan(env_rina, [(self.es_jeruk, 1)], uid="uji-batal-tunggal", bayar=False)
        order = env_rina["pos.order"].browse(env_rina["pos.order"].ub_simpan_pesanan(data)["id"])
        tiket = self._kirim(order)
        tiket.sudo()._simpan_gambar(jpeg_b64())
        dibatalkan = perubahan(order, "batal")
        self.assertLess(stok(self.jeruk), awal)
        data.update(lines=[], amount_total=0)
        hasil = env_rina["pos.order"].ub_simpan_pesanan(data)
        self.assertEqual(hasil["mutasi"][-1]["jenis"], "kembali")
        self.assertFalse(order.lines)
        self.assertEqual(stok(self.jeruk), awal, "bahan butir yang belum diolah kembali")
        batal = self.Tiket.browse(self.Tiket.pos_buat_tiket(order.pos_reference, self.printer.id, dibatalkan,
                                                            "Meja 03")["id"])
        self.assertEqual((batal.pos_order_id, batal.line_ids.jenis, batal.status_olah),
                         (order, "batal", "tidak_perlu"))

    def test_kitchen_konfirmasi_olah_terpisah_dari_kirim(self):
        order = self._pesanan()
        tiket = self._kirim(order)
        with self.assertRaises(AccessError):
            tiket.with_user(self.rina).action_tandai_diolah()
        tiket.with_user(self.ujang).action_tandai_diolah()
        self.assertEqual((tiket.status_olah, tiket.diolah_oleh), ("diolah", self.ujang))
        self.assertEqual(order.ub_item_ids.qty_diolah, 1)
        self.assertEqual(tiket.status_kirim, "belum_terkirim", "konfirmasi olah tidak mengubah status kirim")
        with self.assertRaises(UserError):
            tiket.with_user(self.ujang).action_tandai_diolah()

    def test_hak_akses_tiket(self):
        order = self._pesanan()
        tiket = self._kirim(order)
        self.assertTrue(tiket.with_user(self.ujang).read(["name", "line_ids"]))
        with self.assertRaises(AccessError):
            self.env["ub.tiket.kitchen"].with_user(self.ujang).pos_buat_tiket(
                order.pos_reference, self.printer.id, perubahan(order))
        with self.assertRaises(AccessError):
            tiket.with_user(self.hendra).read(["name"])
        with self.assertRaises(UserError):
            tiket.with_user(self.rina).write({"status_kirim": "terkirim"})
        with self.assertRaises(UserError):
            self.env["ub.tiket.kitchen"].with_user(self.rina).create({"pos_reference": "palsu"})
        with self.assertRaises(UserError):
            self.Tiket.pos_buat_tiket("Order tidak-ada", self.printer.id, perubahan(order))


@tagged("post_install", "-at_install")
class TestTiketKitchenProxy(HttpCase):
    """Endpoint printer tiruan: sukses hanya bila gambar JPEG valid tersimpan pada tiket yang sah."""

    def _cetak(self, data):
        res = self.url_open("/hw_proxy/default_printer_action", headers={"Content-Type": "application/json"},
                            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": {"data": data}}))
        return res.json().get("result")

    def test_tiket_tersimpan_sebagai_gambar(self):
        rina = self.env.ref("unlimited_billiard.user_rina")
        order = buat_pesanan_pos(self.env(user=rina), [(self.env.ref("unlimited_billiard.m10"), 1)], draft=True,
                                 uid="uji-proxy-01")
        printer = self.env.ref("unlimited_billiard.printer_kitchen")
        tiket = self.env["ub.tiket.kitchen"].browse(self.env["ub.tiket.kitchen"].with_user(rina).pos_buat_tiket(
            order.pos_reference, printer.id, perubahan(order))["id"])
        self.authenticate("rina.admin", "unlimited123")
        self.assertFalse(self._cetak("bukan-dict"))
        self.assertFalse(self._cetak({"action": "print_receipt", "receipt": jpeg_b64()}), "tanpa tiket ditolak")
        self.assertFalse(self._cetak({"action": "print_receipt", "receipt": "bukan-jpeg", "ub_tiket_id": tiket.id}))
        self.assertEqual(tiket.status_kirim, "gagal")
        self.assertTrue(self._cetak({"action": "print_receipt", "receipt": jpeg_b64(), "ub_tiket_id": tiket.id}))
        self.assertEqual(tiket.status_kirim, "terkirim")
        self.assertEqual(tiket.gambar_id.mimetype, "image/jpeg")
        self.assertEqual((tiket.gambar_id.res_model, tiket.gambar_id.res_id), ("ub.tiket.kitchen", tiket.id))
        self.assertFalse(self._cetak({"action": "print_receipt", "receipt": jpeg_b64(), "ub_tiket_id": tiket.id}),
                         "tiket terkirim tidak ditimpa")
        self.authenticate("ujang.kitchen", "unlimited123")
        self.assertFalse(self._cetak({"action": "print_receipt", "receipt": jpeg_b64(), "ub_tiket_id": tiket.id}))


class TestFilterHariIni(TransactionCase):
    """FR-02 (D3): filter "Hari Ini" mulai pukul 00.00 waktu lokal pengguna, bukan 00.00 UTC (= 07.00 WIB)."""

    def test_filter_hari_ini_memakai_hari_lokal(self):
        rina = self.env.ref("unlimited_billiard.user_rina")
        for model in ("ub.tiket.kitchen", "ub.sesi.meja"):
            arch = self.env[model].with_user(rina).get_views([(False, "search")])["views"]["search"]["arch"]
            self.assertIn("datetime.datetime.combine(context_today(), datetime.time(0, 0, 0)).to_utc()", arch, model)

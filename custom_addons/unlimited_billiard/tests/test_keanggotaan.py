from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase

from ..models.keanggotaan import hari_ini_wib
from ..models.res_partner import normalisasi_ponsel
from .common import buat_pesanan_pos


class TestKeanggotaan(TransactionCase):
    """R-05 / FR-12: keanggotaan per pembayaran, perpanjangan, status berbasis tanggal, consent, ponsel unik."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.andi, cls.sinta = ref("unlimited_billiard.pelanggan_andi"), ref("unlimited_billiard.pelanggan_sinta")
        cls.rizky = ref("unlimited_billiard.pelanggan_rizky")
        cls.rina = ref("unlimited_billiard.user_rina")
        cls.produk = ref("unlimited_billiard.keanggotaan")
        cls.env_admin = cls.env(user=cls.rina)

    def test_status_data_demo(self):
        self.assertEqual(self.andi.ub_status_member, "aktif")
        self.assertEqual(self.sinta.ub_status_member, "kedaluwarsa")
        self.assertEqual(self.rizky.ub_status_member, "bukan_member")

    def test_kedaluwarsa_otomatis_tanggal_wib(self):
        k = self.env["ub.keanggotaan"].create({"partner_id": self.rizky.id, "tgl_mulai": hari_ini_wib()})
        self.assertEqual(k.tgl_berakhir, k.tgl_mulai + relativedelta(months=1))
        self.assertEqual(self.rizky.ub_status_member, "aktif")
        k.tgl_mulai = hari_ini_wib() - relativedelta(months=1)  # berakhir hari ini → masih aktif
        self.env["ub.keanggotaan"]._cron_kedaluwarsa()
        self.assertEqual((k.status, self.rizky.ub_status_member), ("aktif", "aktif"))
        k.tgl_mulai = hari_ini_wib() - relativedelta(months=1) - timedelta(days=1)
        self.env["ub.keanggotaan"]._cron_kedaluwarsa()
        self.assertEqual((k.status, self.rizky.ub_status_member), ("kedaluwarsa", "kedaluwarsa"))

    def test_beli_keanggotaan_di_pos_aktif_setelah_lunas(self):
        draf = buat_pesanan_pos(self.env_admin, [(self.produk, 1)], partner=self.rizky, draft=True, uid="uji-mbr-01")
        self.assertFalse(self.rizky.ub_keanggotaan_ids, "pesanan draf belum mengaktifkan keanggotaan")
        order = buat_pesanan_pos(self.env_admin, [(self.produk, 1)], partner=self.rizky, uid="uji-mbr-02")
        k = self.rizky.ub_keanggotaan_ids
        self.assertEqual((len(k), k.pos_order_id, k.tgl_mulai), (1, order, hari_ini_wib()))
        self.assertEqual(self.rizky.ub_status_member, "aktif")
        order.action_pos_order_paid()  # retry pembayaran
        self.assertEqual(len(self.rizky.ub_keanggotaan_ids), 1)
        self.assertTrue(draf.exists())

    def test_perpanjangan_member_aktif_dari_tanggal_akhir(self):
        akhir_lama = self.andi.ub_keanggotaan_ids.tgl_berakhir
        buat_pesanan_pos(self.env_admin, [(self.produk, 1)], partner=self.andi, uid="uji-mbr-03")
        baru = self.andi.ub_keanggotaan_ids.sorted("tgl_mulai")[-1]
        self.assertEqual(baru.tgl_mulai, akhir_lama)
        self.assertEqual(self.andi.ub_status_member, "aktif")

    def test_kedaluwarsa_mulai_hari_bayar_dan_qty_dua_bulan(self):
        buat_pesanan_pos(self.env_admin, [(self.produk, 2)], partner=self.sinta, uid="uji-mbr-04")
        baru = self.sinta.ub_keanggotaan_ids.filtered("pos_order_line_id").sorted("urutan")
        self.assertEqual(len(baru), 2)
        self.assertEqual(baru[0].tgl_mulai, hari_ini_wib())
        self.assertEqual(baru[1].tgl_mulai, baru[0].tgl_berakhir)
        self.assertEqual(self.sinta.ub_status_member, "aktif")

    def test_pelanggan_wajib_persetujuan_di_semua_jalur(self):
        Partner = self.env["res.partner"].with_user(self.rina)
        with self.assertRaises(ValidationError):
            Partner.with_context(ub_pelanggan=True).create({"name": "Budi Tanpa Persetujuan"})
        with self.assertRaises(ValidationError):
            Partner.create({"name": "Budi API", "phone": "0813-0000-0001"})  # tanpa context menu
        with self.assertRaises(ValidationError):
            Partner.create_from_ui({"name": "Budi POS"})
        pid = Partner.create_from_ui({"name": "Budi POS", "phone": "0813-0000-0002", "ub_persetujuan_data": True})
        budi = Partner.browse(pid)
        self.assertTrue(budi.ub_tgl_persetujuan)
        self.assertEqual(budi.ub_persetujuan_oleh, self.rina)
        # Pemasok / perusahaan tidak terkena aturan pelanggan.
        self.env["res.partner"].create({"name": "CV Pemasok Baru", "is_company": True, "phone": "0813-0000-0001"})

    def test_ponsel_pelanggan_unik(self):
        self.assertEqual(normalisasi_ponsel("+62 812-1111-2003"), "081211112003")
        Partner = self.env["res.partner"].with_user(self.rina)
        with self.assertRaises(ValidationError):
            Partner.create({"name": "Rizky Ganda", "mobile": "+62 812 1111 2003", "ub_persetujuan_data": True})
        lain = Partner.create({"name": "Dewi", "phone": "0813-9999-0000", "ub_persetujuan_data": True})
        with self.assertRaises(ValidationError):
            lain.write({"phone": "62812-1111-2001"})
        self.env.cr.execute("SELECT 1 FROM pg_indexes WHERE indexname = 'res_partner_ub_telepon_pelanggan_unik'")
        self.assertTrue(self.env.cr.fetchone(), "keunikan dijaga index DB (aman terhadap create bersamaan)")

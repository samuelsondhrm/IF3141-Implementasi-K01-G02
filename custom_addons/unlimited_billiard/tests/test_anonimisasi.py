from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase

from .common import buat_pesanan_pos


class TestAnonimisasi(TransactionCase):
    """R-06 / FR-12 op. (8), UC-13: permintaan dicatat Admin, diputus Manajer, retensi lewat parameter."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina, cls.bayu, cls.hendra = ref("unlimited_billiard.user_rina"), ref("unlimited_billiard.user_bayu"), \
            ref("unlimited_billiard.user_hendra")
        # Fixture sintetis, bukan data pelanggan demo Hari H.
        cls.dewi = cls.env["res.partner"].with_user(cls.rina).create({
            "name": "Dewi Sintetis", "phone": "0899-0000-1111", "email": "dewi@contoh.invalid",
            "street": "Jl. Uji 1", "ub_persetujuan_data": True})
        cls.dewi.write({"phone": "0899-0000-1112"})  # menghasilkan jejak perubahan lama di chatter bila dilacak
        cls.order = buat_pesanan_pos(cls.env(user=cls.rina), [(ref("unlimited_billiard.m09"), 1)], partner=cls.dewi,
                                     uid="uji-anon-01")
        cls.Permintaan = cls.env["ub.permintaan.anonimisasi"]

    def _minta(self):
        return self.Permintaan.with_user(self.rina).create({
            "partner_id": self.dewi.id, "verifikasi_identitas": "Dicocokkan dengan nomor ponsel terdaftar",
            "alasan": "Pelanggan meminta datanya dihapus"})

    def test_pending_ditolak_tidak_mengubah_identitas(self):
        with self.assertRaises(UserError):
            self.Permintaan.with_user(self.rina).create({"partner_id": self.dewi.id})  # tanpa verifikasi
        req = self._minta()
        self.assertEqual((req.status, req.diminta_oleh), ("menunggu", self.rina))
        self.assertEqual(self.dewi.name, "Dewi Sintetis")
        with self.assertRaises(UserError):
            self.dewi.with_user(self.rina).action_anonimkan()  # jalur langsung lama ditutup
        with self.assertRaises(AccessError):
            req.with_user(self.rina).action_setujui()
        with self.assertRaises(AccessError):
            self.Permintaan.with_user(self.hendra).create({"partner_id": self.dewi.id, "verifikasi_identitas": "x"})
        with self.assertRaises(UserError):
            req.with_user(self.bayu).action_tolak()  # tanpa alasan
        req.with_user(self.bayu).alasan_keputusan = "Masih ada sengketa pembayaran"
        req.with_user(self.bayu).action_tolak()
        self.assertEqual((req.status, req.diputus_oleh), ("ditolak", self.bayu))
        self.assertEqual(self.dewi.phone, "0899-0000-1112")

    def _tulis_tracking(self):
        # Tracking chatter baru ditulis saat commit (precommit); jalankan agar terlihat di dalam tes.
        self.env.flush_all()
        self.env.cr.precommit.run()

    def test_admin_tidak_dapat_menganonimkan_langsung(self):
        """M4 FR-12 uji negatif (D15): tanpa persetujuan Manajer identitas tidak berubah."""
        Partner = self.env["res.partner"].with_user(self.rina)
        with self.assertRaises(AccessError):
            Partner.browse(self.dewi.id).write({"ub_is_anonim": True})
        with self.assertRaises(AccessError):
            Partner.create({"name": "Anonim", "phone": "0899-0000-3333", "ub_persetujuan_data": True,
                            "ub_is_anonim": True})
        self.assertFalse(self.dewi.ub_is_anonim)
        Partner.browse(self.dewi.id).write({"name": "Dewi Sintetis Putri"})  # koreksi nama biasa tetap boleh
        Partner.browse(self.dewi.id).copy({"phone": "0899-0000-5555"})  # duplikasi tidak membawa status anonim

    def test_disetujui_pii_hilang_transaksi_tetap(self):
        lain = self.env["res.partner"].create({"name": "Budi Sintetis", "phone": "0899-0000-4444",
                                               "ub_persetujuan_data": True})
        req = self.Permintaan.with_user(self.rina).create({
            "partner_id": lain.id, "verifikasi_identitas": "Dicocokkan dengan nomor ponsel terdaftar"})
        self.dewi.with_user(self.rina).write({"name": "Dewi Sintetis Putri"})
        self._tulis_tracking()
        req.with_user(self.rina).partner_id = self.dewi  # tracking many2one menyimpan nama sebagai teks
        self._tulis_tracking()
        self.assertIn("Dewi", " ".join(req.message_ids.tracking_value_ids.mapped("new_value_char")))
        req.with_user(self.bayu).action_setujui()
        self._tulis_tracking()
        self.assertEqual(req.status, "disetujui")
        self.assertNotIn("Dewi", " ".join(str(v) for v in req.message_ids.tracking_value_ids.mapped(
            lambda t: (t.old_value_char, t.new_value_char))))
        dewi = self.dewi
        self.assertTrue(dewi.ub_is_anonim)
        self.assertNotIn("Dewi", dewi.name)
        self.assertFalse(dewi.phone or dewi.email or dewi.street or dewi.ub_telepon_normal)
        self.assertEqual(self.order.partner_id, dewi)
        self.assertEqual(self.order.amount_total, 8000)
        pesan = self.env["mail.message"].search([("model", "=", "res.partner"), ("res_id", "=", dewi.id)])
        teks = " ".join(pesan.mapped(lambda m: str(m.body))) + " ".join(pesan.tracking_value_ids.mapped(
            lambda t: "%s %s" % (t.old_value_char, t.new_value_char)))
        for identitas in ("Dewi", "0899", "dewi@contoh"):
            self.assertNotIn(identitas, teks)
        with self.assertRaises(UserError):
            req.with_user(self.bayu).action_setujui()  # keputusan ulang tidak diproses
        with self.assertRaises(UserError):
            dewi.with_user(self.rina).write({"phone": "0899-0000-1111"})

    def test_retensi_nonaktif_secara_default(self):
        self.assertEqual(self.env["ir.config_parameter"].sudo().get_param("unlimited_billiard.retensi_bulan"), "0")
        self.assertEqual(self.Permintaan._cron_retensi(), 0)
        self.assertFalse(self.dewi.ub_is_anonim)

    def test_retensi_anonimkan_yang_memenuhi_syarat_sekali(self):
        self.env["ir.config_parameter"].sudo().set_param("unlimited_billiard.retensi_bulan", "24")
        lama = self.env["res.partner"].create({"name": "Pelanggan Lama Sintetis", "phone": "0899-0000-2222",
                                               "ub_persetujuan_data": True})
        self.env.cr.execute("UPDATE res_partner SET create_date = now() - interval '3 years' WHERE id IN %s",
                            [(lama.id, self.dewi.id)])
        self.env.cr.execute("UPDATE pos_order SET date_order = now() - interval '1 month' WHERE id = %s",
                            [self.order.id])
        lama.invalidate_recordset()
        self.assertEqual(self.Permintaan._cron_retensi(), 1)
        self.assertTrue(lama.ub_is_anonim)
        self.assertFalse(self.dewi.ub_is_anonim, "masih bertransaksi dalam masa retensi")
        self.assertEqual(self.Permintaan._cron_retensi(), 0)
        self.assertEqual(self.Permintaan.search([("partner_id", "=", lama.id)]).sumber, "retensi")

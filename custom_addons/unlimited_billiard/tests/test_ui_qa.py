from datetime import datetime, time, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, tagged

from .common import buka_sesi_kas


@tagged("post_install", "-at_install")
class TestUiQa(HttpCase):
    """Skenario QA Handoff 03 (TC-OPN-04, TC-PRICE-04/05, TC-SHF-03, TC-TBL-03) dijalankan di browser lewat tour
    (static/tests/tours/qa_tours.js). Tanpa Chrome/websocket-client, Odoo melewati (skip) test ini."""

    def setUp(self):
        super().setUp()
        ref = self.env.ref
        self.ujang, self.fajar, self.bayu, self.rina = (ref("unlimited_billiard." + x) for x in (
            "user_ujang", "user_fajar", "user_bayu", "user_rina"))
        for user in (self.ujang, self.fajar, self.bayu, self.rina):
            user.password = user.login  # start_tour login memakai password = login

    def _form(self, record):
        return "/web#model=%s&id=%d&view_type=form" % (record._name, record.id)

    def _pos(self, tour, user):
        config = buka_sesi_kas(self.env).config_id
        self.start_tour("/pos/ui?config_id=%d" % config.id, tour, login=user.login)

    def test_opname_dihitung(self):
        opname = self.env["ub.stock.opname"].with_user(self.ujang).create({})
        self.start_tour(self._form(opname), "ub_qa_opname_dihitung", login=self.ujang.login)
        opname.invalidate_recordset()
        self.assertEqual(opname.status, "menunggu_validasi")
        diisi = opname.line_ids.filtered(lambda l: l.jumlah_fisik == 1234)
        self.assertEqual(len(diisi), 1)
        self.assertTrue(all(opname.line_ids.mapped("sudah_dihitung")))
        # Tandai Semua hanya menandai bahan yang belum dihitung (bahan yang diisi manual tidak ikut dihitung).
        self.assertTrue(opname.message_ids.filtered(
            lambda m: "Tandai Semua Dihitung: %d bahan" % (len(opname.line_ids) - 1) in m.body))

    def test_serah_terima_filter_tanpa_konfirmasi(self):
        Serah = self.env["ub.serah.terima.shift"].with_user(self.ujang)
        self.assertFalse(Serah.search([]))  # data modul tidak memuat serah terima
        menunggu, final, keberatan = (Serah.create({"penerima_id": self.fajar.id}) for _i in range(3))
        final.with_user(self.fajar).action_konfirmasi()
        keberatan = keberatan.with_user(self.fajar)
        keberatan.keberatan = "Ayam fillet kurang 0,1 kg"
        keberatan.action_catat_keberatan()
        self.start_tour("/web#action=unlimited_billiard.ub_serah_terima_shift_action", "ub_qa_serah_terima_filter",
                        login=self.ujang.login)

    def test_catatan_penerima_dan_log_note(self):
        rec = self.env["ub.serah.terima.shift"].with_user(self.ujang).create({"penerima_id": self.fajar.id})
        self.start_tour(self._form(rec), "ub_qa_catatan_penerima_readonly", login=self.ujang.login)
        self.start_tour(self._form(rec), "ub_qa_catatan_penerima_diisi", login=self.fajar.login)
        rec.invalidate_recordset()
        self.assertEqual(rec.catatan_penerima, "Stok ayam sudah saya cek ulang")
        self.assertEqual(rec.status, "terkonfirmasi")
        note = rec.message_ids.filtered(lambda m: "dicek ulang setelah final" in m.body)
        self.assertEqual(note.author_id, self.fajar.partner_id)

    def test_form_aturan_sewa_manajer(self):
        early = self.env.ref("unlimited_billiard.pricelist_early_time")
        member_malam = self.env.ref("unlimited_billiard.pricelist_member_malam")
        self.start_tour(self._form(early), "ub_qa_aturan_sewa_form", login=self.bayu.login)
        self.start_tour(self._form(member_malam), "ub_qa_aturan_sewa_tumpang_tindih", login=self.bayu.login)
        (early | member_malam).invalidate_recordset()
        self.assertEqual((early.ub_jam_mulai, early.ub_jam_selesai), (11, 15))
        self.assertEqual(member_malam.ub_jam_mulai, 19)
        audit = self.env["ub.audit.harga"].search([("jenis", "=", "aturan")])
        self.assertEqual((audit.pricelist_id, audit.aktor_id), (early, self.bayu))
        # Selain Manajer, grup Aturan Sewa Meja tidak ada di form.
        arch = early.with_user(self.rina).get_views([(False, "form")])["views"]["form"]["arch"]
        self.assertNotIn("ub_jam_mulai", arch)

    def test_pos_alasan_harga_manajer(self):
        self._pos("ub_qa_alasan_harga", self.bayu)
        line = self.env["pos.order.line"].search([("ub_alasan_harga", "=", "Kompensasi keluhan pelanggan")])
        self.assertEqual(line.price_unit, 5000)
        audit = self.env["ub.audit.harga"].search([("jenis", "=", "transaksi")])
        # Penolakan tanpa alasan tidak tercatat; persetujuan tercatat sekali.
        self.assertEqual((audit.line_uuid, audit.aktor_id, audit.harga_master, audit.harga_baru),
                         (line.uuid, self.bayu, 8000, 5000))

    def test_pos_alasan_harga_admin_ditolak(self):
        self._pos("ub_qa_alasan_harga_admin", self.rina)
        self.assertFalse(self.env["pos.order.line"].search([("discount", "=", 10)]))
        self.assertFalse(self.env["ub.audit.harga"].search([("jenis", "=", "transaksi")]))

    def test_pos_rincian_periode(self):
        Sesi = self.env["ub.sesi.meja"]
        Sesi.search([("status", "!=", "selesai")]).status = "selesai"
        # Kemarin 13.30–15.30 WIB (06.30–08.30 UTC). Jam server dibekukan pada 15.30 selama tour.
        kemarin = fields.Date.today() - timedelta(days=1)
        mulai = datetime.combine(kemarin, time(6, 30))
        sekarang = mulai + timedelta(hours=2)
        sesi = Sesi.create({"meja_id": self.env.ref("unlimited_billiard.meja_03").id,
                            "partner_id": self.env.ref("unlimited_billiard.pelanggan_rizky").id, "jam_mulai": mulai})
        with patch.object(fields.Datetime, "now", staticmethod(lambda *a, **k: sekarang)):
            self._pos("ub_qa_rincian_periode", self.rina)
        sesi.invalidate_recordset()
        self.assertEqual((sesi.status, sesi.jam_selesai, sesi.biaya_sewa), ("selesai", sekarang, 59000))

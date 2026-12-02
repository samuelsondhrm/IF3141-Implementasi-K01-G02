from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

from .common import buka_sesi_kas


@tagged("post_install", "-at_install")
class TestUiQa(HttpCase):
    """Langkah QA manual Handoff 04 (G1, G2, G3, G5, G6) dijalankan di browser lewat tour.
    Tanpa Chrome/websocket-client, Odoo melewati (skip) test ini."""

    def setUp(self):
        super().setUp()
        ref = self.env.ref
        self.ujang, self.fajar, self.bayu, self.rina = (ref("unlimited_billiard." + x) for x in (
            "user_ujang", "user_fajar", "user_bayu", "user_rina"))
        for user in (self.ujang, self.fajar, self.bayu, self.rina):
            user.password = user.login  # start_tour login memakai password = login

    def _form(self, record):
        return "/web#model=%s&id=%d&view_type=form" % (record._name, record.id)

    def test_opname_tandai_semua_dihitung(self):
        opname = self.env["ub.stock.opname"].with_user(self.ujang).create({})
        opname.line_ids[:1].write({"sudah_dihitung": True})
        self.start_tour(self._form(opname), "ub_qa_opname_dihitung", login=self.ujang.login)
        opname.invalidate_recordset()
        self.assertTrue(all(opname.line_ids.mapped("sudah_dihitung")))
        self.assertTrue(opname.message_ids.filtered(
            lambda m: "Tandai Semua Dihitung: %d bahan" % (len(opname.line_ids) - 1) in m.body))

    def test_catatan_penerima_hanya_penerima(self):
        rec = self.env["ub.serah.terima.shift"].with_user(self.ujang).create({"penerima_id": self.fajar.id})
        self.start_tour(self._form(rec), "ub_qa_catatan_penerima_readonly", login=self.ujang.login)
        self.start_tour(self._form(rec), "ub_qa_catatan_penerima_diisi", login=self.fajar.login)
        rec.invalidate_recordset()
        self.assertEqual(rec.catatan_penerima, "Stok ayam sudah saya cek ulang")

    def test_form_aturan_sewa_manajer(self):
        early = self.env.ref("unlimited_billiard.pricelist_early_time")
        self.start_tour(self._form(early), "ub_qa_aturan_sewa_form", login=self.bayu.login)
        early.invalidate_recordset()
        self.assertEqual((early.ub_jam_mulai, early.ub_jam_selesai), (11, 15))
        audit = self.env["ub.audit.harga"].search([("jenis", "=", "aturan"), ("pricelist_id", "=", early.id)])
        self.assertEqual(audit.aktor_id, self.bayu)
        # Selain Manajer, grup Aturan Sewa Meja tidak ada di form.
        arch = early.with_user(self.rina).get_views([(False, "form")])["views"]["form"]["arch"]
        self.assertNotIn("ub_jam_mulai", arch)

    def test_pos_alasan_harga(self):
        config = buka_sesi_kas(self.env).config_id
        self.start_tour("/pos/ui?config_id=%d" % config.id, "ub_qa_alasan_harga", login=self.bayu.login)
        line = self.env["pos.order.line"].search([("ub_alasan_harga", "=", "Kompensasi keluhan pelanggan")])
        self.assertEqual(line.price_unit, 5000)
        audit = self.env["ub.audit.harga"].search([("jenis", "=", "transaksi"), ("line_uuid", "=", line.uuid)])
        self.assertEqual((audit.aktor_id, audit.harga_master, audit.harga_baru), (self.bayu, 8000, 5000))

    def test_pos_rincian_periode(self):
        config = buka_sesi_kas(self.env).config_id
        Sesi = self.env["ub.sesi.meja"]
        Sesi.search([("status", "!=", "selesai")]).status = "selesai"
        # Sesi dibuka dari backend 24 jam lalu: pasti melewati Early Time dan Reguler.
        sesi = Sesi.create({"meja_id": self.env.ref("unlimited_billiard.meja_03").id,
                            "jam_mulai": fields.Datetime.now() - timedelta(hours=24)})
        self.start_tour("/pos/ui?config_id=%d" % config.id, "ub_qa_rincian_periode", login=self.rina.login)
        sesi.invalidate_recordset()
        self.assertEqual(sesi.status, "selesai")

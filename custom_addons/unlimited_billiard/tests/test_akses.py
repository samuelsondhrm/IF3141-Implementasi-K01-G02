import re

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessDenied, AccessError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import JsonRpcException, TransactionCase

from .common import buka_sesi_kas


class TestAkses(TransactionCase):
    """R-01 / FR-14: empat aktor bisnis, Owner baca-saja, tanpa eskalasi hak oleh Manajer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina, cls.ujang = ref("unlimited_billiard.user_rina"), ref("unlimited_billiard.user_ujang")
        cls.bayu, cls.hendra = ref("unlimited_billiard.user_bayu"), ref("unlimited_billiard.user_hendra")

    def test_peran_akun_demo(self):
        self.assertTrue(self.rina.has_group("unlimited_billiard.group_ub_admin"))
        self.assertTrue(self.ujang.has_group("unlimited_billiard.group_ub_kitchen"))
        self.assertFalse(self.ujang.has_group("point_of_sale.group_pos_user"))
        self.assertTrue(self.bayu.has_group("unlimited_billiard.group_ub_manajer"))
        self.assertFalse(self.bayu.has_group("base.group_system"))
        self.assertTrue(self.hendra.has_group("unlimited_billiard.group_ub_owner"))
        for grup in ("stock.group_stock_user", "purchase.group_purchase_user", "point_of_sale.group_pos_user",
                     "unlimited_billiard.group_ub_admin", "base.group_erp_manager"):
            self.assertFalse(self.hendra.has_group(grup), grup)

    def test_owner_membaca_dan_mengekspor_lima_laporan(self):
        env = self.env(user=self.hendra)
        for model, kolom in (("ub.laporan.kas", ["sesi", "user_id", "tunai", "selisih_akhir"]),
                             ("report.pos.order", ["product_id", "price_total"]),
                             ("purchase.report", ["partner_id", "price_total"]),
                             ("ub.laporan.selisih.opname", ["bahan_id", "selisih_rupiah"]),
                             ("ub.keanggotaan", ["partner_id", "status"]),
                             ("loyalty.card", ["partner_id", "points"]),
                             ("ub.riwayat.poin", ["partner_id", "poin"])):
            env[model].search_read([], kolom, limit=5)
            env[model].search([], limit=5).export_data(kolom)
        env["report.pos.order"].read_group([], ["price_total:sum"], ["product_categ_id"])
        self.assertTrue(self.hendra.has_group("base.group_allow_export"))

    def test_owner_membuka_menu_laporan_seperti_web_client(self):
        """Setiap aksi menu Laporan dibuka dengan spesifikasi kolom view-nya (web_search_read / read_group)."""
        env = self.env(user=self.hendra)
        menu_ids = env["ir.ui.menu"].load_menus(False)
        laporan = self.env.ref("unlimited_billiard.menu_ub_laporan")
        self.assertIn(laporan.id, menu_ids)
        self.assertNotIn(self.env.ref("stock.menu_stock_root").id, menu_ids, "Owner tidak melihat menu Inventory")
        for menu in laporan.child_id:
            action = menu.action.sudo()
            Model = env[action.res_model]
            views = Model.get_views([(False, mode.replace("tree", "list")) for mode in action.view_mode.split(",")])
            for jenis, view in views["views"].items():
                kolom = {f.get("name") for f in etree.fromstring(view["arch"]).iter("field")}
                if jenis == "list":
                    spec = {f: {"fields": {"display_name": {}}} if Model._fields[f].type == "many2one" else {}
                            for f in kolom if f in Model._fields}
                    Model.web_search_read([], spec, limit=5)
                elif jenis == "pivot":
                    ukuran = [f for f in kolom if Model._fields[f].type in ("float", "monetary", "integer")]
                    Model.read_group([], ukuran or ["__count"], [])

    def test_owner_tidak_dapat_menulis(self):
        env = self.env(user=self.hendra)
        andi = self.env.ref("unlimited_billiard.pelanggan_andi")
        percobaan = [
            lambda: env["ub.keanggotaan"].create({"partner_id": andi.id}),
            lambda: env["ub.keanggotaan"].browse(self.env.ref("unlimited_billiard.keanggotaan_andi").id).write(
                {"tgl_mulai": "2026-01-01"}),
            lambda: env["ub.keanggotaan"].browse(self.env.ref("unlimited_billiard.keanggotaan_andi").id).unlink(),
            lambda: env["res.partner"].browse(andi.id).write({"name": "X"}),
            lambda: env["product.product"].browse(self.env.ref("unlimited_billiard.m07").id).write({"list_price": 1}),
            lambda: env["stock.move.line"].create({}),  # base.group_user punya CRUD bawaan di model ini
            lambda: env["loyalty.card"].browse(self.env.ref("unlimited_billiard.kartu_andi").id).write({"points": 999}),
            lambda: env["purchase.order"].create({"partner_id": self.env.ref("unlimited_billiard.s01").id}),
        ]
        for aksi in percobaan:
            with self.assertRaises(AccessError):
                aksi()

    def test_owner_tidak_membaca_stok_dan_pemakaian_bahan(self):
        env = self.env(user=self.hendra)
        for model in ("stock.quant", "stock.move", "stock.move.line", "stock.picking", "stock.valuation.layer",
                      "stock.warehouse.orderpoint", "mrp.bom", "ub.stock.opname", "ub.stock.opname.line",
                      "ub.mutasi.stok", "ub.serah.terima.shift"):
            with self.assertRaises(AccessError, msg=model):
                env[model].search_read([], limit=1)

    def test_admin_dan_kitchen_dibatasi(self):
        with self.assertRaises(AccessError):
            self.env["ub.audit.akses"].with_user(self.rina).search([])
        with self.assertRaises(AccessError):
            self.env["pos.order"].with_user(self.ujang).check_access_rights("create")  # Kitchen hanya baca
        with self.assertRaises(AccessError):
            self.env["ub.keanggotaan"].with_user(self.rina).create(
                {"partner_id": self.env.ref("unlimited_billiard.pelanggan_rizky").id})
        with self.assertRaises(AccessError):
            self.env["product.product"].with_user(self.rina).browse(
                self.env.ref("unlimited_billiard.m07").id).write({"list_price": 1})

    def test_laporan_keuangan_hanya_manajer_dan_owner(self):
        """QR-9 (D18): 100% percobaan Admin & Kitchen membaca laporan penjualan/pembelian/poin ditolak."""
        for model in ("report.pos.order", "purchase.report", "ub.riwayat.poin"):
            for user in (self.rina, self.ujang):
                with self.assertRaises(AccessError, msg="%s %s" % (model, user.login)):
                    self.env[model].with_user(user).search_read([], limit=1)
            for user in (self.bayu, self.hendra):
                self.env[model].with_user(user).search_read([], limit=1)

    def test_rekap_kas_admin_hanya_sesi_sendiri(self):
        sesi = buka_sesi_kas(self.env(user=self.rina))
        Rekap = self.env["ub.laporan.kas"]
        self.assertIn(sesi.id, Rekap.with_user(self.rina).search([]).ids)
        self.assertEqual(Rekap.with_user(self.rina).search([]).user_id, self.rina)
        sesi.sudo().user_id = self.env.ref("unlimited_billiard.user_dimas")  # shift Admin lain
        self.assertNotIn(sesi.id, Rekap.with_user(self.rina).search([]).ids)
        for user in (self.bayu, self.hendra):
            self.assertIn(sesi.id, Rekap.with_user(user).search([]).ids, user.login)
        with self.assertRaises(AccessError):
            Rekap.with_user(self.ujang).search([])

    def test_pengguna_baru_tanpa_hak_bawaan_template(self):
        """FR-14 (D1): pengguna baru hanya mendapat grup yang dipilih Manajer."""
        Users = self.env["res.users"].with_user(self.bayu)
        kosong = Users.create({"name": "Uji Tanpa Grup", "login": "uji.kosong"})
        dapur = Users.create({"name": "Uji Kitchen", "login": "uji.kitchen",
                              "groups_id": [Command.set([self.env.ref("unlimited_billiard.group_ub_kitchen").id])]})
        self.assertTrue(kosong.has_group("base.group_user"))
        for grup in ("point_of_sale.group_pos_user", "stock.group_stock_manager", "purchase.group_purchase_user",
                     "account.group_account_manager", "mrp.group_mrp_manager", "base.group_partner_manager",
                     "base.group_erp_manager", "unlimited_billiard.group_ub_admin"):
            self.assertFalse(kosong.has_group(grup), grup)
            self.assertFalse(dapur.has_group(grup), grup)
        self.assertTrue(dapur.has_group("unlimited_billiard.group_ub_kitchen"))

    def test_peran_ub_tampil_tanpa_debug(self):
        """FR-14 (D4): peran UB dipilih di form pengguna tanpa mode debug."""
        ub = self.env["res.groups"].search([("category_id", "=", self.env.ref("unlimited_billiard.module_category_ub").id)])
        urut = ub.sorted(lambda g: (len(g.trans_implied_ids & ub), g.id))
        self.assertEqual(urut[-1], self.env.ref("unlimited_billiard.group_ub_manajer"))
        nama = "sel_groups_" + "_".join(str(i) for i in urut.ids)
        # Tanpa request, node groups="base.group_no_one" dibuang seperti saat mode debug mati.
        form = self.env.ref("base.view_users_form").id
        arch = self.env["res.users"].with_user(self.bayu).get_views([(form, "form")])["views"]["form"]["arch"]
        self.assertIn('name="%s"' % nama, arch)
        self.assertEqual(self.bayu.read([nama])[0][nama], self.env.ref("unlimited_billiard.group_ub_manajer").id)
        dimas = self.env["res.users"].with_user(self.bayu).browse(self.env.ref("unlimited_billiard.user_dimas").id)
        dimas.write({nama: self.env.ref("unlimited_billiard.group_ub_kitchen").id})  # Admin → Kitchen
        self.assertTrue(dimas.has_group("unlimited_billiard.group_ub_kitchen"))
        self.assertFalse(dimas.has_group("unlimited_billiard.group_ub_admin"))

    def test_owner_dan_kitchen_tidak_membaca_kontak_pelanggan(self):
        """FR-14 (D6): nama pelanggan terbaca untuk laporan, ponsel/email/alamat tidak."""
        andi = self.env.ref("unlimited_billiard.pelanggan_andi")
        for user in (self.hendra, self.ujang):
            Partner = self.env["res.partner"].with_user(user)
            self.assertEqual(Partner.search_read([("id", "=", andi.id)], ["name"])[0]["name"], andi.name)
            self.assertNotIn("phone", Partner.check_field_access_rights("read", None))  # read() tanpa daftar kolom
            for kolom in ("phone", "mobile", "email", "street"):
                with self.assertRaises(AccessError, msg="%s %s" % (user.login, kolom)):
                    Partner.search_read([("id", "=", andi.id)], ["name", kolom])
        with self.assertRaises(AccessError):  # Owner boleh ekspor laporan, tetapi tidak kontak pelanggan
            self.env["res.partner"].with_user(self.hendra).browse(andi.id).export_data(["name", "phone"])
        with self.assertRaises(AccessError):
            self.env["ub.keanggotaan"].with_user(self.hendra).search([]).export_data(["partner_id/phone"])
        for user in (self.rina, self.bayu):
            self.assertEqual(self.env["res.partner"].with_user(user).browse(andi.id).read(["phone"])[0]["phone"],
                             andi.phone)

    def test_owner_dan_kitchen_login_browser(self):
        """D6 regresi: login browser membaca user.tz (field partner) sebagai user; prefetch kolom kontak tidak boleh galat."""
        for user in (self.hendra, self.ujang):
            self.env.invalidate_all()
            sendiri = user.with_user(user)
            sendiri.tz, sendiri.login_date  # res_users._login; galat AccessError bila prefetch ditolak
            self.env.invalidate_all()
            self.assertEqual(self.env.ref("unlimited_billiard.pelanggan_andi").with_user(user).name,
                             self.env.ref("unlimited_billiard.pelanggan_andi").name)

    def test_manajer_kelola_peran_tanpa_eskalasi(self):
        Users = self.env["res.users"].with_user(self.bayu)
        dimas = Users.browse(self.env.ref("unlimited_billiard.user_dimas").id)
        dimas.write({"groups_id": [Command.set([self.env.ref("unlimited_billiard.group_ub_kitchen").id])]})
        self.assertTrue(dimas.has_group("unlimited_billiard.group_ub_kitchen"))
        audit = self.env["ub.audit.akses"].search([("user_id", "=", dimas.id)], limit=1)
        self.assertEqual(audit.aktor_id, self.bayu)
        self.assertIn("Kitchen", audit.perubahan)
        self.assertNotIn("password", (audit.grup_sebelum + audit.grup_sesudah + audit.perubahan).lower())
        with self.assertRaises(AccessError):
            dimas.write({"groups_id": [Command.link(self.env.ref("base.group_system").id)]})
        with self.assertRaises(AccessError):
            Users.browse(self.env.ref("base.user_admin").id).write({"active": False})
        with self.assertRaises(AccessError):
            self.env.ref("unlimited_billiard.group_ub_admin").with_user(self.bayu).write(
                {"implied_ids": [Command.link(self.env.ref("base.group_system").id)]})
        dimas.write({"active": False})
        self.assertTrue(self.env["ub.audit.akses"].search([("user_id", "=", dimas.id), ("aktif_sesudah", "=", False)]))


@tagged("post_install", "-at_install")
class TestLogin(HttpCase):
    def test_login_nonaktif_ditolak(self):
        with self.assertRaises(AccessDenied):
            self.authenticate("lina.admin", "unlimited123")
        self.authenticate("rina.admin", "unlimited123")

    def test_login_browser_kitchen_owner(self):
        """D6 regresi: halaman login mengirim cookie tz sehingga Odoo membaca user.tz; Kitchen/Owner tetap bisa masuk."""
        for login in ("ujang.kitchen", "hendra.owner"):
            self.opener.cookies.clear()
            self.opener.cookies.set("tz", "Asia/Jakarta")
            csrf = re.search(r'name="csrf_token" value="([^"]+)"', self.url_open("/web/login").text).group(1)
            res = self.url_open("/web/login", data={"login": login, "password": "unlimited123", "csrf_token": csrf},
                                allow_redirects=False)
            self.assertEqual(res.status_code, 303, login)

    def test_daftar_pengguna_lewat_url_hanya_manajer(self):
        """FR-14 (D5): /web#action=base.action_res_users ditolak untuk Admin, bukan hanya menunya disembunyikan."""
        self.authenticate("rina.admin", "unlimited123")
        with self.assertRaisesRegex(JsonRpcException, "AccessError"):
            self.make_jsonrpc_request("/web/action/load", {"action_id": "base.action_res_users"})
        self.make_jsonrpc_request("/web/action/load", {"action_id": "unlimited_billiard.ub_pelanggan_action"})
        self.authenticate("bayu.manajer", "unlimited123")
        aksi = self.make_jsonrpc_request("/web/action/load", {"action_id": "base.action_res_users"})
        self.assertEqual(aksi["res_model"], "res.users")

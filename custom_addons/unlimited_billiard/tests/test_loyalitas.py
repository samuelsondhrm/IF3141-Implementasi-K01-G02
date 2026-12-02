from datetime import datetime, timedelta

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase

from .common import data_pesanan, kirim_pesanan


def wib(jam, menit=0):
    return datetime(2026, 11, 17, jam, menit) - timedelta(hours=7)


class TestLoyalitas(TransactionCase):
    """R-05 / FR-12 UC-04: 1 poin per Rp10.000 Sewa + F&B (dibulatkan ke bawah), sekali per pesanan lunas."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.rina = ref("unlimited_billiard.user_rina")
        cls.env = cls.env(user=cls.rina)
        cls.rizky = ref("unlimited_billiard.pelanggan_rizky")
        cls.program = ref("unlimited_billiard.loyalty_poin_unlimited")
        cls.kartu_rizky = ref("unlimited_billiard.kartu_rizky")
        cls.reward = cls.program.reward_ids
        cls.es_teh = ref("unlimited_billiard.m09")
        cls.env["ub.sesi.meja"].sudo().search([("status", "!=", "selesai")]).write({"status": "selesai"})

    def _konfirmasi(self, order, kartu, poin_klien):
        return order.confirm_coupon_programs({str(kartu.id): {
            "program_id": self.program.id, "coupon_id": kartu.id, "partner_id": kartu.partner_id.id,
            "points": poin_klien, "line_codes": []}})

    def test_rizky_5_jadi_18(self):
        """Meja 03 10.45–12.45 (sewa Rp44.000) + F&B Rp92.000 + parkir motor Rp3.000 → eligible Rp136.000."""
        ref = self.env.ref
        sesi = self.env["ub.sesi.meja"].sudo().create({
            "meja_id": ref("unlimited_billiard.meja_03").id, "partner_id": self.rizky.id,
            "pos_reference": "Order uji-loy-01", "jam_mulai": wib(10, 45)})
        sesi.write({"jam_selesai": wib(12, 45), "status": "selesai"})
        self.assertEqual(sesi.biaya_sewa, 44000)
        data = data_pesanan(self.env, [
            (ref("unlimited_billiard.sewa_meja"), 1, {"price_unit": 44000, "ub_sesi_meja_id": sesi.id}),
            (ref("unlimited_billiard.m03"), 2), (ref("unlimited_billiard.m07"), 1), (ref("unlimited_billiard.m02"), 1),
            (ref("unlimited_billiard.parkir_motor"), 1)], partner=self.rizky, uid="uji-loy-01")
        order = kirim_pesanan(self.env, data, draft=False)
        self.assertEqual(order.amount_total, 139000)
        self.assertEqual(self.kartu_rizky.points, 5, "poin belum bertambah sebelum dibukukan")
        self._konfirmasi(order, self.kartu_rizky, 13.6)  # klien POS menghitung pecahan
        self.assertEqual(self.kartu_rizky.points, 18)
        self._konfirmasi(order, self.kartu_rizky, 13.6)  # retry
        self.assertEqual(self.kartu_rizky.points, 18)
        riwayat = self.env["ub.riwayat.poin"].sudo().search([("order_id", "=", order.id)])
        self.assertEqual((riwayat.jenis, riwayat.poin, riwayat.saldo_setelah), ("dapat", 13, 18))

    def _tukar(self, saldo, uid):
        self.kartu_rizky.sudo().points = saldo
        self.env.flush_all()
        data = data_pesanan(self.env, [
            (self.es_teh, 1),
            (self.es_teh, 1, {"price_unit": -8000, "is_reward_line": True, "reward_id": self.reward.id,
                              "points_cost": 50, "reward_identifier_code": "r1"})],
            partner=self.rizky, uid=uid)
        order = kirim_pesanan(self.env, data, draft=False)
        self._konfirmasi(order, self.kartu_rizky, -50)
        return order

    def test_tukar_50_poin_es_teh(self):
        self._tukar(50, "uji-loy-50")
        self.assertEqual(self.kartu_rizky.points, 0)
        self._tukar(75, "uji-loy-75")
        self.assertEqual(self.kartu_rizky.points, 25)
        self.assertTrue(self.env["ub.riwayat.poin"].sudo().search([("jenis", "=", "tukar"), ("poin", "=", -50)]))

    def test_tukar_49_poin_ditolak(self):
        self.kartu_rizky.sudo().points = 49
        self.env.flush_all()
        with self.assertRaises(UserError):  # assertRaises Odoo memakai savepoint: perubahan di dalamnya dibatalkan
            self._tukar(49, "uji-loy-49")
        self.kartu_rizky.invalidate_recordset(["points"])
        self.assertEqual(self.kartu_rizky.points, 49)
        self.assertFalse(self.env["pos.order"].search([("pos_reference", "=", "Order uji-loy-49")]))

    def test_poin_hanya_setelah_lunas(self):
        data = data_pesanan(self.env, [(self.es_teh, 2)], partner=self.rizky, uid="uji-loy-draf", bayar=False)
        order = kirim_pesanan(self.env, data, draft=True)
        with self.assertRaises(UserError):
            self._konfirmasi(order, self.kartu_rizky, 1)

    def test_saldo_poin_dapat_diekspor_manajer_owner(self):
        """QR-8 / FR-11: Saldo Poin Loyalitas dapat diekspor Manajer dan Owner (daftar → Export, pivot → XLSX)."""
        aksi = self.env.ref("unlimited_billiard.ub_laporan_poin_action").sudo()
        self.assertIn("pivot", aksi.view_mode.split(","))
        domain = [("program_id.program_type", "=", "loyalty")]
        for xmlid in ("unlimited_billiard.user_bayu", "unlimited_billiard.user_hendra"):
            user = self.env.ref(xmlid)
            self.assertTrue(user.has_group("base.group_allow_export"))
            Kartu = self.env["loyalty.card"].with_user(user)
            baris = Kartu.search(domain).export_data(["partner_id", "program_id", "points"])["datas"]
            self.assertIn(["Rizky Ramadhan", "Poin Unlimited", 5.0], baris)
            total = Kartu.read_group(domain, ["points:sum"], ["partner_id"])
            self.assertIn(5.0, [g["points"] for g in total if g["partner_id"][1] == "Rizky Ramadhan"])

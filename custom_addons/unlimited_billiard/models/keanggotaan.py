from datetime import datetime

import pytz
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

# Nilai status mengikuti STD Keanggotaan M4 (Gambar 1.1.a).
STATUS = [("aktif", "Aktif"), ("kedaluwarsa", "Kedaluwarsa")]
TZ = pytz.timezone("Asia/Jakarta")


def hari_ini_wib():
    """Tanggal bisnis WIB, tidak bergantung zona waktu pengguna/cron (cron berjalan sebagai OdooBot/UTC)."""
    return datetime.now(TZ).date()


class Keanggotaan(models.Model):
    """D-14 Keanggotaan (FR-12): masa member 1 bulan per unit pembayaran Rp375.000.

    Keputusan pemilik proyek (1 Des 2026): tiap qty = 1 bulan; member aktif diperpanjang dari tanggal akhir
    sebelumnya, member baru/kedaluwarsa mulai pada hari bayar.
    """

    _name = "ub.keanggotaan"
    _description = "Keanggotaan Pelanggan"
    _inherit = ["mail.thread"]
    _order = "tgl_mulai desc, id desc"

    partner_id = fields.Many2one("res.partner", string="Pelanggan", required=True, ondelete="restrict",
                                 tracking=True, domain=[("is_company", "=", False)])
    tgl_mulai = fields.Date(string="Tanggal Mulai", required=True, default=lambda self: hari_ini_wib(), tracking=True)
    tgl_berakhir = fields.Date(string="Tanggal Berakhir", compute="_compute_tgl_berakhir", store=True)
    status = fields.Selection(STATUS, default="aktif", required=True, readonly=True, tracking=True)
    pos_order_id = fields.Many2one("pos.order", string="Bukti Bayar", readonly=True, ondelete="set null",
                                   groups="unlimited_billiard.group_ub_admin")
    pos_order_line_id = fields.Many2one("pos.order.line", string="Baris Bukti Bayar", readonly=True,
                                        ondelete="set null", index=True, groups="unlimited_billiard.group_ub_admin")
    referensi_bayar = fields.Char(related="pos_order_id.pos_reference", store=True, string="Referensi Pembayaran")
    urutan = fields.Integer(string="Bulan ke-", default=1, readonly=True)

    _sql_constraints = [
        # Retry action_pos_order_paid tidak boleh membuat keanggotaan kedua untuk unit pembayaran yang sama.
        ("pembayaran_unik", "unique(pos_order_line_id, urutan)", "Unit pembayaran keanggotaan ini sudah tercatat."),
    ]

    @api.depends("tgl_mulai")
    def _compute_tgl_berakhir(self):
        for rec in self:
            rec.tgl_berakhir = rec.tgl_mulai and rec.tgl_mulai + relativedelta(months=1)

    @api.depends("partner_id", "tgl_mulai", "tgl_berakhir")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = _("%(nama)s (%(mulai)s – %(akhir)s)", nama=rec.partner_id.name or "",
                                 mulai=rec.tgl_mulai or "", akhir=rec.tgl_berakhir or "")

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._tandai_kedaluwarsa()  # data lama yang masa berlakunya sudah lewat langsung kedaluwarsa
        return records

    def _tandai_kedaluwarsa(self):
        lewat = self.filtered(lambda r: r.status == "aktif" and r.tgl_berakhir < hari_ini_wib())
        lewat.status = "kedaluwarsa"

    @api.model
    def _cron_kedaluwarsa(self):
        """Cron harian: aktif → kedaluwarsa setelah tanggal berakhir lewat (tanggal WIB)."""
        self.search([("status", "=", "aktif"), ("tgl_berakhir", "<", hari_ini_wib())])._tandai_kedaluwarsa()
        # Status pelanggan dihitung dari tanggal; segarkan juga yang masa berikutnya baru mulai hari ini.
        self.env["res.partner"].search([("ub_keanggotaan_ids", "!=", False)])._compute_ub_status_member()

    @api.model
    def _buat_dari_pesanan(self, orders):
        """Aktivasi hanya setelah pembayaran sah (dipanggil dari action_pos_order_paid)."""
        produk = self.env.ref("unlimited_billiard.keanggotaan")
        Keanggotaan = self.sudo()
        for order in orders.filtered(lambda o: o.partner_id and o.state in ("paid", "done", "invoiced")):
            for line in order.lines.filtered(lambda l: l.product_id == produk and l.qty > 0):
                for urutan in range(1, int(line.qty) + 1):
                    if Keanggotaan.search_count([("pos_order_line_id", "=", line.id), ("urutan", "=", urutan)]):
                        continue
                    Keanggotaan.create({
                        "partner_id": order.partner_id.id, "tgl_mulai": self._tgl_mulai_berikut(order.partner_id),
                        "pos_order_id": order.id, "pos_order_line_id": line.id, "urutan": urutan,
                    })

    @api.model
    def _tgl_mulai_berikut(self, partner):
        hari_ini = hari_ini_wib()
        akhir = max(partner.sudo().ub_keanggotaan_ids.filtered(lambda k: k.tgl_berakhir >= hari_ini)
                    .mapped("tgl_berakhir"), default=False)
        return akhir or hari_ini

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .akses import ADMIN, MANAJER, cek_peran

STATUS = [("menunggu", "Menunggu Keputusan"), ("disetujui", "Disetujui (Dianonimkan)"), ("ditolak", "Ditolak")]
PARAM_RETENSI = "unlimited_billiard.retensi_bulan"


class PermintaanAnonimisasi(models.Model):
    """R-06 / FR-12 op. (8), UC-13: Admin mencatat permintaan terverifikasi, Manajer memutuskan."""

    _name = "ub.permintaan.anonimisasi"
    _description = "Permintaan Anonimisasi Pelanggan"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(string="Nomor", readonly=True, default="/", copy=False)
    partner_id = fields.Many2one("res.partner", string="Pelanggan", required=True, ondelete="restrict",
                                 domain=[("is_company", "=", False), ("ub_is_anonim", "=", False)], tracking=True)
    sumber = fields.Selection([("permintaan", "Permintaan Pelanggan"), ("retensi", "Retensi Otomatis")],
                              default="permintaan", required=True, readonly=True)
    diminta_oleh = fields.Many2one("res.users", string="Dicatat Oleh", default=lambda self: self.env.user,
                                   readonly=True)
    waktu_permintaan = fields.Datetime(default=fields.Datetime.now, readonly=True)
    verifikasi_identitas = fields.Char(string="Cara Verifikasi Identitas",
                                       help="Mis. dicocokkan dengan nomor ponsel terdaftar. Jangan menyalin data pribadi.")
    alasan = fields.Text(string="Alasan Permintaan")
    status = fields.Selection(STATUS, default="menunggu", required=True, readonly=True, tracking=True)
    diputus_oleh = fields.Many2one("res.users", string="Diputus Oleh", readonly=True, tracking=True)
    waktu_keputusan = fields.Datetime(readonly=True)
    alasan_keputusan = fields.Text(string="Alasan Keputusan", tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        # Jalur retensi memakai sudo() dari cron; context tidak dipakai sebagai otorisasi.
        cek_peran(self.env, ADMIN, pesan=_("Hanya Admin atau Manajer Operasional yang mencatat permintaan anonimisasi."))
        for vals in vals_list:
            if not self.env.su and not vals.get("verifikasi_identitas"):
                raise UserError(_("Catat cara verifikasi identitas pemohon sebelum menyimpan permintaan."))
            vals["name"] = self.env["ir.sequence"].sudo().next_by_code("ub.permintaan.anonimisasi") or "/"
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and set(vals) - {"alasan_keputusan", "message_main_attachment_id"} \
                and any(r.status != "menunggu" for r in self):
            raise UserError(_("Permintaan yang sudah diputus tidak dapat diubah."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_("Permintaan anonimisasi adalah jejak audit dan tidak dapat dihapus."))
        return super().unlink()

    def _cek_bisa_diputus(self):
        cek_peran(self.env, MANAJER, pesan=_("Hanya Manajer Operasional yang memutuskan permintaan anonimisasi."))
        self.env.cr.execute("SELECT id FROM ub_permintaan_anonimisasi WHERE id IN %s FOR UPDATE", [tuple(self.ids)])
        self.invalidate_recordset(["status"])
        if any(r.status != "menunggu" for r in self):
            raise UserError(_("Permintaan ini sudah diputus."))

    def action_setujui(self):
        self._cek_bisa_diputus()
        for rec in self:
            rec.partner_id._ub_anonimkan(rec)
        self.sudo().write({"status": "disetujui", "diputus_oleh": self.env.user.id,
                           "waktu_keputusan": fields.Datetime.now()})

    def action_tolak(self):
        self._cek_bisa_diputus()
        if any(not r.alasan_keputusan for r in self):
            raise UserError(_("Isi Alasan Keputusan sebelum menolak permintaan."))
        self.sudo().write({"status": "ditolak", "diputus_oleh": self.env.user.id,
                           "waktu_keputusan": fields.Datetime.now()})

    @api.model
    def _cron_retensi(self):
        """Anonimisasi otomatis pelanggan yang tidak bertransaksi selama N bulan (parameter, default 0 = nonaktif).

        Durasi retensi belum ditetapkan pemilik proyek; parameter sengaja nonaktif sampai kebijakan disetujui.
        Berbeda dari kedaluwarsa keanggotaan: pelanggan dengan keanggotaan aktif tidak disentuh.
        """
        bulan = int(self.env["ir.config_parameter"].sudo().get_param(PARAM_RETENSI, "0") or 0)
        if bulan <= 0:
            return 0
        batas = fields.Datetime.now() - relativedelta(months=bulan)
        Partner = self.env["res.partner"].sudo()
        kandidat = Partner.search([("ub_persetujuan_data", "=", True), ("ub_is_anonim", "=", False),
                                   ("is_company", "=", False), ("parent_id", "=", False),
                                   ("ub_status_member", "!=", "aktif"), ("create_date", "<", batas)])
        Order = self.env["pos.order"].sudo()
        aktif = set(Order.search([("partner_id", "in", kandidat.ids), ("date_order", ">=", batas)])
                    .mapped("partner_id").ids)
        selesai = 0
        for partner in kandidat.filtered(lambda p: p.id not in aktif and not p.user_ids):
            rec = self.sudo().create({
                "partner_id": partner.id, "sumber": "retensi",
                "alasan": _("Retensi %s bulan tanpa transaksi", bulan),
            })
            partner._ub_anonimkan(rec)
            rec.write({"status": "disetujui", "waktu_keputusan": fields.Datetime.now(),
                       "alasan_keputusan": _("Otomatis oleh cron retensi")})
            selesai += 1
        return selesai

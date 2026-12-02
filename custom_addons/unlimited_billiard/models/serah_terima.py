from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

from .akses import KITCHEN, cek_peran

# Nilai status mengikuti baseline M4 (Tabel 2.4): MenungguKonfirmasi, Terkonfirmasi, Keberatan.
STATUS = [
    ("menunggu_konfirmasi", "Menunggu Konfirmasi"),
    ("terkonfirmasi", "Terkonfirmasi"),
    ("keberatan", "Keberatan"),
]


class SerahTerimaShift(models.Model):
    """D-19 SerahTerimaShift / K-15 (FR-05). Setelah dikonfirmasi/keberatan, record dan detailnya final."""

    _name = "ub.serah.terima.shift"
    _description = "Serah Terima Shift Kitchen"
    _inherit = ["mail.thread"]
    _order = "waktu desc"

    waktu = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True)
    penyerah_id = fields.Many2one(
        "res.users", string="Penyerah", required=True, default=lambda self: self.env.user, readonly=True
    )
    penerima_id = fields.Many2one("res.users", string="Penerima", required=True, tracking=True)
    status = fields.Selection(STATUS, default="menunggu_konfirmasi", required=True, readonly=True, tracking=True)
    catatan = fields.Text()
    keberatan = fields.Text(tracking=True)
    catatan_penerima = fields.Text(string="Catatan Penerima", tracking=True)
    detail_ids = fields.One2many("ub.detail.serah.terima", "serah_terima_id", string="Bahan Kritis")
    is_bermasalah = fields.Boolean(string="Bermasalah", compute="_compute_is_bermasalah", store=True,
                                   help="Ada selisih hitung cepat, kondisi bahan bermasalah, atau keberatan penerima.")
    # STD 1.1.e / UC-16: pergantian shift tanpa serah terima terkonfirmasi (masih menunggu atau keberatan).
    is_tanpa_konfirmasi = fields.Boolean(string="Tanpa Serah Terima Terkonfirmasi", compute="_compute_is_tanpa_konfirmasi",
                                         store=True)

    @api.depends("status")
    def _compute_is_tanpa_konfirmasi(self):
        for rec in self:
            rec.is_tanpa_konfirmasi = rec.status in ("menunggu_konfirmasi", "keberatan")

    @api.depends("status", "detail_ids.is_berbeda", "detail_ids.kondisi_bermasalah")
    def _compute_is_bermasalah(self):
        for rec in self:
            rec.is_bermasalah = rec.status == "keberatan" or any(
                d.is_berbeda or d.kondisi_bermasalah for d in rec.detail_ids)

    @api.depends("waktu", "penyerah_id")
    def _compute_display_name(self):
        for rec in self:
            waktu = fields.Datetime.context_timestamp(rec, rec.waktu).strftime("%d/%m/%Y %H:%M") if rec.waktu else ""
            rec.display_name = _("Serah Terima %(waktu)s", waktu=waktu)

    @api.constrains("penyerah_id", "penerima_id")
    def _check_beda_orang(self):
        if any(rec.penyerah_id == rec.penerima_id for rec in self):
            raise ValidationError(_("Penyerah dan penerima shift harus orang yang berbeda."))

    @api.constrains("penerima_id")
    def _check_penerima_kitchen(self):
        if any(not rec.penerima_id.has_group(KITCHEN) for rec in self):
            raise ValidationError(_("Penerima shift harus akun Kitchen."))

    @api.model_create_multi
    def create(self, vals_list):
        cek_peran(self.env, KITCHEN, pesan=_("Serah terima shift dicatat oleh Kitchen."))
        if not self.env.su:
            for vals in vals_list:
                for kunci in ("status", "penyerah_id", "waktu"):
                    vals.pop(kunci, None)
        records = super().create(vals_list)
        records.filtered(lambda r: not r.detail_ids).action_bandingkan_stok()
        return records

    def write(self, vals):
        # Keterangan setelah final lewat Log note di chatter (message_post tidak melewati write ini).
        if not self.env.su:
            if any(r.status != "menunggu_konfirmasi" for r in self):
                raise UserError(_("Serah terima yang sudah dikonfirmasi/keberatan bersifat final. "
                                  "Tambahkan keterangan lewat Log note."))
            if {"status", "penyerah_id", "waktu"} & set(vals):
                raise UserError(_("Status serah terima hanya berubah lewat Konfirmasi/Catat Keberatan."))
            penerima = all(r.penerima_id == self.env.user for r in self)
            if "catatan_penerima" in vals and not penerima:
                raise UserError(_("Catatan penerima diisi oleh penerima shift."))
            boleh = {"keberatan", "catatan_penerima"} if penerima else set()
            if any(r.penyerah_id != self.env.user for r in self) and set(vals) - boleh:
                raise UserError(_("Hanya penyerah yang mengubah isi serah terima; penerima mengisi keberatan."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(r.status != "menunggu_konfirmasi" or r.penyerah_id != self.env.user for r in self):
            raise UserError(_("Serah terima final atau milik orang lain tidak dapat dihapus."))
        return super().unlink()

    def _cek_bisa_diproses(self):
        self.env.cr.execute("SELECT id FROM ub_serah_terima_shift WHERE id IN %s FOR UPDATE", [tuple(self.ids)])
        self.invalidate_recordset(["status"])
        for rec in self:
            if rec.status != "menunggu_konfirmasi":
                raise UserError(_("Serah terima ini sudah diproses."))
            if rec.penerima_id != self.env.user:
                raise UserError(_("Hanya penerima shift (%s) yang boleh memproses.", rec.penerima_id.name))

    def action_bandingkan_stok(self):
        """bandingkanStok(): isi/segarkan stok sistem semua bahan bertag Bahan Kritis."""
        tag = self.env.ref("unlimited_billiard.tag_bahan_kritis")
        bahan = self.env["product.product"].search([("product_tag_ids", "in", tag.ids)], order="name")
        for rec in self:
            if rec.status != "menunggu_konfirmasi":
                raise UserError(_("Serah terima ini sudah diproses."))
            if not self.env.su and rec.penyerah_id != self.env.user:
                raise UserError(_("Hanya penyerah yang menyegarkan stok sistem."))
            existing = {d.bahan_id: d for d in rec.detail_ids}
            for product in bahan:
                if product in existing:
                    existing[product].sudo().stok_sistem = product.qty_available
                else:
                    # Hitung cepat diisi awal = stok sistem; penyerah cukup mengubah yang berbeda.
                    rec.sudo().detail_ids = [fields.Command.create({
                        "bahan_id": product.id,
                        "stok_sistem": product.qty_available,
                        "hitung_cepat": product.qty_available,
                    })]

    def action_konfirmasi(self):
        """konfirmasi(): penerima menyetujui hasil hitung cepat."""
        self._cek_bisa_diproses()
        self.sudo().write({"status": "terkonfirmasi"})

    def action_catat_keberatan(self):
        """catatKeberatan(): penerima menolak hasil hitung cepat dengan alasan."""
        self._cek_bisa_diproses()
        if any(not rec.keberatan for rec in self):
            raise UserError(_("Isi kolom Keberatan terlebih dahulu."))
        self.sudo().write({"status": "keberatan"})


class DetailSerahTerima(models.Model):
    """D-20 DetailSerahTerima."""

    _name = "ub.detail.serah.terima"
    _description = "Detail Serah Terima Shift"

    serah_terima_id = fields.Many2one("ub.serah.terima.shift", required=True, ondelete="cascade")
    bahan_id = fields.Many2one("product.product", string="Bahan", required=True)
    uom_id = fields.Many2one(related="bahan_id.uom_id")
    stok_sistem = fields.Float(digits="Product Unit of Measure", readonly=True)
    hitung_cepat = fields.Float(digits="Product Unit of Measure")
    kondisi = fields.Char(string="Catatan Kondisi")
    kondisi_bermasalah = fields.Boolean(string="Kondisi Bermasalah")
    is_berbeda = fields.Boolean(string="Berbeda", compute="_compute_is_berbeda", store=True)

    _sql_constraints = [
        ("bahan_unik", "unique(serah_terima_id, bahan_id)", "Bahan sudah ada di serah terima ini."),
    ]

    @api.depends("hitung_cepat", "stok_sistem", "bahan_id.uom_id.rounding")
    def _compute_is_berbeda(self):
        for line in self:
            rounding = line.bahan_id.uom_id.rounding or 0.01
            line.is_berbeda = float_compare(line.hitung_cepat, line.stok_sistem, precision_rounding=rounding) != 0

    def _cek_boleh_ubah(self, induk, vals):
        if self.env.su:
            return
        if any(i.status != "menunggu_konfirmasi" or i.penyerah_id != self.env.user for i in induk):
            raise UserError(_("Detail serah terima hanya diubah penyerah selama menunggu konfirmasi."))
        if {"stok_sistem", "bahan_id", "serah_terima_id"} & set(vals):
            raise UserError(_("Stok sistem diisi otomatis lewat Bandingkan Stok."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            induk = self.env["ub.serah.terima.shift"].browse(vals.get("serah_terima_id"))
            self._cek_boleh_ubah(induk, {k: v for k, v in vals.items() if k != "serah_terima_id"})
        return super().create(vals_list)

    def write(self, vals):
        self._cek_boleh_ubah(self.serah_terima_id, vals)
        return super().write(vals)

    def unlink(self):
        self._cek_boleh_ubah(self.serah_terima_id, {})
        return super().unlink()

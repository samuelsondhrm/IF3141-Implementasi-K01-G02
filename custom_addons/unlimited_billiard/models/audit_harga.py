from odoo import _, fields, models
from odoo.exceptions import UserError

JENIS = [("aturan", "Perubahan Aturan Harga"), ("transaksi", "Harga/Diskon di Luar Aturan")]


class AuditHarga(models.Model):
    """D-24 JejakAudit khusus harga (FR-13; UC-04 perubahan aturan, UC-11 langkah 13 harga di luar aturan).
    Hanya dibuat server lewat sudo() setelah cek peran; tidak dapat diubah atau dihapus."""

    _name = "ub.audit.harga"
    _description = "Audit Harga"
    _order = "id desc"

    jenis = fields.Selection(JENIS, required=True, readonly=True)
    aktor_id = fields.Many2one("res.users", string="Aktor", required=True, readonly=True)
    waktu = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True)
    pricelist_id = fields.Many2one("product.pricelist", string="Aturan/Pricelist", readonly=True,
                                   ondelete="set null", context={"active_test": False})
    order_id = fields.Many2one("pos.order", string="Pesanan", readonly=True, ondelete="set null")
    pos_reference = fields.Char(string="Referensi Pesanan", readonly=True)
    line_uuid = fields.Char(string="UUID Baris", readonly=True, index=True)
    produk_id = fields.Many2one("product.product", string="Produk", readonly=True)
    harga_master = fields.Float(string="Harga Aturan", readonly=True)
    harga_baru = fields.Float(string="Harga Baru", readonly=True)
    diskon = fields.Float(string="Diskon (%)", readonly=True)
    alasan = fields.Text(readonly=True)
    sebelum = fields.Text(readonly=True)
    sesudah = fields.Text(readonly=True)

    def write(self, vals):
        if not self.env.su:
            raise UserError(_("Jejak audit harga tidak dapat diubah."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_("Jejak audit harga tidak dapat dihapus."))
        return super().unlink()

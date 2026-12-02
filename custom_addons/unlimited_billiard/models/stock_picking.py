from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

from .akses import ADMIN, MANAJER, cek_peran

FIELD_FAKTUR_PICKING = {"ub_no_faktur", "ub_tgl_faktur"}
FIELD_FAKTUR_MOVE = {"ub_qty_faktur", "ub_harga_faktur"}


class StockPicking(models.Model):
    """D-23 PenerimaanBarang (FR-07, UC-21/22): Kitchen mencatat jumlah diterima; Admin mencocokkan faktur
    (nomor, qty, harga per baris) lalu memvalidasi. Stok dan harga pokok (AVCO) berubah hanya saat validasi sukses."""

    _inherit = "stock.picking"

    ub_no_faktur = fields.Char(string="No. Faktur Pemasok", tracking=True, copy=False)
    ub_tgl_faktur = fields.Date(string="Tanggal Faktur", tracking=True, copy=False)
    ub_divalidasi_oleh = fields.Many2one("res.users", string="Divalidasi Oleh", readonly=True, copy=False)
    ub_waktu_validasi = fields.Datetime(string="Waktu Validasi", readonly=True, copy=False)

    def write(self, vals):
        if FIELD_FAKTUR_PICKING & set(vals):
            cek_peran(self.env, ADMIN, pesan=_("Data faktur pemasok diisi oleh Admin."))
        return super().write(vals)

    def _ub_penerimaan_po(self):
        return self.filtered(lambda p: p.picking_type_code == "incoming")

    def button_validate(self):
        penerimaan = self._ub_penerimaan_po()
        if penerimaan:
            cek_peran(self.env, ADMIN, pesan=_("Validasi penerimaan barang dilakukan Admin setelah faktur dicocokkan; "
                                              "Kitchen cukup mencatat jumlah yang diterima."))
            penerimaan._ub_cek_faktur()
        res = super().button_validate()
        selesai = penerimaan.filtered(lambda p: p.state == "done" and not p.ub_divalidasi_oleh)
        if selesai:
            selesai.sudo().write({"ub_divalidasi_oleh": self.env.user.id, "ub_waktu_validasi": fields.Datetime.now()})
        return res

    def _ub_cek_faktur(self):
        """Dijalankan sebelum Odoo menyelesaikan move, baik dari tombol Validate maupun wizard backorder."""
        sudah = self.filtered(lambda p: p.state in ("done", "cancel"))
        if sudah:
            raise UserError(_("Penerimaan %s sudah diproses; validasi ulang tidak menambah stok.",
                              ", ".join(sudah.mapped("name"))))
        tanpa_faktur = self.filtered(lambda p: not p.ub_no_faktur)
        if tanpa_faktur:
            raise UserError(_("Isi No. Faktur Pemasok sebelum memvalidasi penerimaan: %s",
                              ", ".join(tanpa_faktur.mapped("name"))))
        salah = []
        for move in self.move_ids.filtered(lambda m: m.state not in ("done", "cancel") and m.quantity):
            if float_compare(move.ub_qty_faktur, move.quantity, precision_rounding=move.product_uom.rounding):
                salah.append(_("%(p)s: qty faktur %(f)s ≠ diterima %(d)s %(u)s", p=move.product_id.display_name,
                               f=move.ub_qty_faktur, d=move.quantity, u=move.product_uom.name))
            harga_po = move._ub_harga_po()
            if harga_po is not None and float_compare(move.ub_harga_faktur, harga_po,
                                                      precision_rounding=move.company_id.currency_id.rounding):
                salah.append(_("%(p)s: harga faktur %(f)s ≠ harga PO %(h)s per %(u)s", p=move.product_id.display_name,
                               f=move.ub_harga_faktur, h=harga_po, u=move.product_uom.name))
        if salah:
            raise UserError(_("Faktur tidak cocok dengan penerimaan/PO, stok dan harga pokok tidak diubah:\n%s",
                              "\n".join(salah)))


class StockMove(models.Model):
    _inherit = "stock.move"

    ub_qty_faktur = fields.Float(string="Qty Faktur", digits="Product Unit of Measure", copy=False)
    ub_harga_faktur = fields.Float(string="Harga Faktur/Satuan", digits="Product Price", copy=False)
    ub_selisih_po = fields.Float(string="Selisih dari PO", digits="Product Unit of Measure",
                                 compute="_compute_ub_selisih_po")

    @api.depends("quantity", "product_uom_qty")
    def _compute_ub_selisih_po(self):
        for move in self:
            move.ub_selisih_po = move.quantity - move.product_uom_qty

    def write(self, vals):
        if FIELD_FAKTUR_MOVE & set(vals):
            cek_peran(self.env, ADMIN, pesan=_("Data faktur pemasok diisi oleh Admin."))
        return super().write(vals)

    def _ub_harga_po(self):
        line = self.purchase_line_id
        if not line:
            return None
        return line.product_uom._compute_price(line.price_unit, self.product_uom)


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    ub_alasan_tolak = fields.Text(string="Alasan Penolakan", tracking=True, copy=False)

    def button_approve(self, force=False):
        # Bawaan Odoo diam-diam melewati PO yang tidak boleh disetujui; di sini ditolak terang-terangan.
        if not self.env.su and any(not po._approval_allowed() for po in self):
            raise UserError(_("Persetujuan PO hanya oleh Manajer Operasional."))
        return super().button_approve(force=force)

    def action_ub_tolak(self):
        """FR-07 op. (3): Manajer menolak PO dengan alasan; PO kembali ke Draf untuk diperbaiki Admin."""
        cek_peran(self.env, MANAJER, "purchase.group_purchase_manager",
                  pesan=_("Hanya Manajer Operasional yang menolak PO."))
        for po in self:
            if po.state != "to approve":
                raise UserError(_("Hanya PO yang menunggu persetujuan yang dapat ditolak."))
            if not po.ub_alasan_tolak:
                raise UserError(_("Isi Alasan Penolakan terlebih dahulu."))
        self.button_cancel()
        self.button_draft()
        for po in self:
            po.message_post(body=_("PO ditolak oleh %(u)s: %(a)s", u=self.env.user.name, a=po.ub_alasan_tolak))


class StockWarehouseOrderpoint(models.Model):
    _inherit = "stock.warehouse.orderpoint"

    def action_replenish(self, force_to_max=False):
        cek_peran(self.env, ADMIN, pesan=_("Order Once (draf PO dari Replenishment) hanya dapat dilakukan oleh Admin."))
        # sudo setelah cek peran: Odoo ikut menulis/menghapus aturan manual sementara, sedangkan Admin hanya
        # boleh membaca aturan stok minimum (master data Manajer). PO yang terbentuk tetap draf.
        return super(StockWarehouseOrderpoint, self.sudo().with_context(ub_jaga_aturan=True)).action_replenish(
            force_to_max=force_to_max)

    def unlink(self):
        # Bawaan Order Once menghapus aturan manual buatan superuser yang qty_to_order-nya 0; aturan stok
        # minimum data master (min/max terisi) bukan aturan sementara dan harus tetap ada.
        if self.env.context.get("ub_jaga_aturan"):
            self = self.filtered(lambda o: not (o.product_min_qty or o.product_max_qty))
        return super(StockWarehouseOrderpoint, self).unlink()

    def _unlink_processed_orderpoints(self):
        # Dipanggil saat menu Replenishment dibuka: bawaan menghapus aturan manual buatan superuser yang qty_to_order-nya
        # 0, termasuk aturan data master. sudo agar Admin/Kitchen (tanpa hak hapus) tetap bisa membuka menu.
        dihapus = super(StockWarehouseOrderpoint, self.sudo().with_context(ub_jaga_aturan=True))._unlink_processed_orderpoints()
        return (dihapus - dihapus.exists()).with_env(self.env)  # yang dijaga tidak ikut dikeluarkan dari laporan

    def action_replenish_auto(self):
        cek_peran(self.env, MANAJER, pesan=_("Pengadaan otomatis hanya dapat diaktifkan Manajer Operasional."))
        return super().action_replenish_auto()

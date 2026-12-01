from collections import defaultdict

from odoo import _, api, fields, models
from odoo.tools import float_compare, float_is_zero

JENIS_MUTASI = [
    ("potong", "Potong Bahan"),
    ("kembali", "Kembalikan Bahan (batal sebelum olah)"),
    ("batal_diolah", "Batal Setelah Diolah (bahan tidak kembali)"),
]


class ItemPesanan(models.Model):
    """R-02 / FR-03: posisi stok per butir pesanan POS (kunci = uuid baris dari layar POS).

    qty_dipotong adalah jumlah butir yang bahannya sudah dipotong; setiap sinkron pesanan hanya memotong
    atau mengembalikan selisihnya, sehingga kirim ulang payload/tiket/pembayaran tidak memotong dua kali.
    """

    _name = "ub.item.pesanan"
    _description = "Butir Pesanan POS (posisi stok)"
    _order = "order_id, id"

    order_id = fields.Many2one("pos.order", string="Pesanan", required=True, ondelete="restrict", index=True)
    line_uuid = fields.Char(string="UUID Baris", required=True, readonly=True)
    line_id = fields.Many2one("pos.order.line", string="Baris Pesanan", ondelete="set null", readonly=True)
    product_id = fields.Many2one("product.product", string="Menu", required=True, readonly=True)
    qty_dipotong = fields.Float(string="Qty Bahan Terpotong", digits="Product Unit of Measure", readonly=True)
    qty_diolah = fields.Float(string="Qty Diolah Kitchen", digits="Product Unit of Measure", readonly=True)
    mutasi_ids = fields.One2many("ub.mutasi.stok", "item_id", string="Mutasi", readonly=True)

    _sql_constraints = [
        ("uuid_unik", "unique(order_id, line_uuid)", "Butir pesanan sudah tercatat."),
    ]

    def _tambah_diolah(self, qty):
        for item in self:
            item.qty_diolah = min(item.qty_dipotong, item.qty_diolah + qty)


class MutasiStok(models.Model):
    """Jurnal mutasi bahan per butir; setiap baris menunjuk picking/stock move Odoo yang sah."""

    _name = "ub.mutasi.stok"
    _description = "Mutasi Bahan POS"
    _order = "id desc"

    item_id = fields.Many2one("ub.item.pesanan", required=True, ondelete="restrict", index=True, readonly=True)
    order_id = fields.Many2one(related="item_id.order_id", store=True, string="Pesanan")
    product_id = fields.Many2one(related="item_id.product_id", store=True, string="Menu")
    revisi = fields.Integer(required=True, readonly=True)
    jenis = fields.Selection(JENIS_MUTASI, required=True, readonly=True)
    qty = fields.Float(string="Qty Butir", digits="Product Unit of Measure", required=True, readonly=True)
    picking_id = fields.Many2one("stock.picking", string="Transfer Stok", readonly=True)
    move_ids = fields.One2many(related="picking_id.move_ids", string="Stock Move")
    alasan = fields.Char(readonly=True)
    user_id = fields.Many2one("res.users", string="Oleh", default=lambda self: self.env.user, readonly=True)
    waktu = fields.Datetime(default=fields.Datetime.now, readonly=True)
    referensi = fields.Char(compute="_compute_referensi", store=True)

    _sql_constraints = [
        ("revisi_unik", "unique(item_id, revisi)", "Revisi mutasi butir ini sudah tercatat."),
    ]

    @api.depends("item_id.order_id.pos_reference", "item_id.line_uuid", "revisi")
    def _compute_referensi(self):
        for rec in self:
            rec.referensi = "%s / %s / rev %s" % (rec.item_id.order_id.pos_reference or rec.item_id.order_id.name,
                                                  rec.item_id.line_uuid, rec.revisi)


class PosOrder(models.Model):
    _inherit = "pos.order"

    ub_item_ids = fields.One2many("ub.item.pesanan", "order_id", string="Butir (Posisi Stok)", readonly=True)
    ub_mutasi_ids = fields.One2many("ub.mutasi.stok", "order_id", string="Mutasi Bahan", readonly=True)

    # --- sinkron stok -------------------------------------------------------------------------------------------

    def _ub_kunci(self):
        """Kunci baris pesanan agar dua sinkron bersamaan tidak memotong selisih yang sama dua kali."""
        if self.ids:
            self.env.cr.execute("SELECT id FROM pos_order WHERE id IN %s FOR UPDATE", [tuple(self.ids)])

    @staticmethod
    def _ub_baris_stok(line):
        return line.product_id.type in ("product", "consu") and not line.refunded_orderline_id and line.qty > 0

    def _ub_sinkron_stok(self, alasan=False):
        """Samakan bahan terpotong dengan isi pesanan di server (FR-03, M4 hlm. 174-176)."""
        self._ub_kunci()
        for order in self:
            if order.state == "cancel" and not order.ub_item_ids:
                continue
            target, baris = defaultdict(float), {}
            if order.state != "cancel":
                for line in order.lines.filtered(self._ub_baris_stok):
                    kunci = line.uuid or "produk-%s" % line.product_id.id
                    target[kunci] += line.qty
                    baris[kunci] = line
            items = {i.line_uuid: i for i in order.ub_item_ids}
            for kunci in list(target) + [k for k in items if k not in target]:
                item = items.get(kunci)
                line = baris.get(kunci)
                if not item:
                    item = self.env["ub.item.pesanan"].sudo().create({
                        "order_id": order.id, "line_uuid": kunci, "product_id": line.product_id.id,
                    })
                if line and item.line_id != line:
                    item.sudo().line_id = line
                rounding = item.product_id.uom_id.rounding
                delta = target.get(kunci, 0.0) - item.qty_dipotong
                if float_compare(delta, 0, precision_rounding=rounding) > 0:
                    order._ub_potong(item, delta)
                elif float_compare(delta, 0, precision_rounding=rounding) < 0:
                    order._ub_kurangi(item, -delta, alasan or _("Dikurangi/dihapus dari pesanan POS"))

    def _ub_tujuan(self):
        picking_type = self.config_id.picking_type_id
        if self.partner_id.property_stock_customer:
            return self.partner_id.property_stock_customer
        if picking_type.default_location_dest_id:
            return picking_type.default_location_dest_id
        return self.env["stock.warehouse"]._get_partner_locations()[0]

    def _ub_mutasi(self, item, jenis, qty, picking=False, alasan=False):
        return self.env["ub.mutasi.stok"].sudo().create({
            "item_id": item.id, "revisi": len(item.mutasi_ids) + 1, "jenis": jenis, "qty": qty,
            "picking_id": picking and picking.id, "alasan": alasan,
        })

    def _ub_buat_picking(self, picking_type, lokasi_asal, lokasi_tujuan, item, rev, gerak):
        """gerak = [(product, qty dalam UoM produk)]. Picking diselesaikan langsung (stok real-time)."""
        Picking = self.env["stock.picking"].sudo()
        picking = Picking.create({
            "picking_type_id": picking_type.id, "location_id": lokasi_asal.id, "location_dest_id": lokasi_tujuan.id,
            "partner_id": self.partner_id.id, "origin": "%s / %s / rev %s" % (self.name, item.line_uuid, rev),
            "pos_session_id": self.session_id.id, "pos_order_id": self.id, "move_type": "direct",
            "company_id": self.company_id.id,
        })
        moves = self.env["stock.move"].sudo().create([{
            "name": item.product_id.display_name, "product_id": product.id, "product_uom": product.uom_id.id,
            "product_uom_qty": qty, "picking_id": picking.id, "picking_type_id": picking_type.id,
            "location_id": lokasi_asal.id, "location_dest_id": lokasi_tujuan.id, "company_id": self.company_id.id,
        } for product, qty in gerak])
        moves = moves._action_confirm()  # BoM kit (pos_mrp/mrp) dipecah menjadi move komponen di sini
        for move in moves:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking._action_done()
        return picking

    def _ub_potong(self, item, qty):
        picking_type = self.config_id.picking_type_id
        rev = len(item.mutasi_ids) + 1
        picking = self._ub_buat_picking(picking_type, picking_type.default_location_src_id, self._ub_tujuan(),
                                        item, rev, [(item.product_id, qty)])
        self._ub_mutasi(item, "potong", qty, picking)
        item.sudo().qty_dipotong += qty

    def _ub_sisa_komponen(self, item):
        """Snapshot komponen yang masih 'terpakai' oleh butir: Σ move potong - Σ move kembali (UoM produk)."""
        sisa = defaultdict(float)
        for mutasi in item.mutasi_ids.filtered(lambda m: m.jenis in ("potong", "kembali")):
            tanda = 1 if mutasi.jenis == "potong" else -1
            for move in mutasi.picking_id.move_ids.filtered(lambda m: m.state == "done"):
                sisa[move.product_id] += tanda * move.product_qty
        return sisa

    def _ub_kurangi(self, item, qty, alasan):
        bisa_kembali = max(0.0, item.qty_dipotong - item.qty_diolah)
        kembali = min(qty, bisa_kembali)
        sudah_diolah = qty - kembali
        if not float_is_zero(kembali, precision_rounding=item.product_id.uom_id.rounding):
            # Kembalikan sesuai komponen yang dulu benar-benar dipotong, bukan BoM saat ini.
            fraksi = kembali / item.qty_dipotong
            gerak = [(p, q * fraksi) for p, q in self._ub_sisa_komponen(item).items()
                     if not float_is_zero(q * fraksi, precision_rounding=p.uom_id.rounding)]
            picking = False
            if gerak:
                picking_type = self.config_id.picking_type_id
                retur = picking_type.return_picking_type_id or picking_type
                # Kembali ke lokasi asal pemotongan (Kitchen), bukan lokasi tujuan bawaan tipe retur.
                lokasi_stok = picking_type.default_location_src_id
                picking = self._ub_buat_picking(retur, self._ub_tujuan(), lokasi_stok, item,
                                                len(item.mutasi_ids) + 1, gerak)
            self._ub_mutasi(item, "kembali", kembali, picking, alasan)
        if not float_is_zero(sudah_diolah, precision_rounding=item.product_id.uom_id.rounding):
            self._ub_mutasi(item, "batal_diolah", sudah_diolah, alasan=alasan)
            item.sudo().qty_diolah -= sudah_diolah
        item.sudo().qty_dipotong -= qty

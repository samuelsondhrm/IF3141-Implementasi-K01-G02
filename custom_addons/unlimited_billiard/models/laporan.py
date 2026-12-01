from odoo import fields, models, tools


class LaporanSelisihOpname(models.Model):
    """Laporan selisih stock opname untuk Owner/Manajer (FR-04/FR-11): hanya selisih dan nilai rupiahnya,
    tanpa stok sistem/jumlah fisik (Owner tidak boleh membaca data stok)."""

    _name = "ub.laporan.selisih.opname"
    _description = "Laporan Selisih Stock Opname"
    _auto = False
    _order = "tanggal desc, bahan_id"
    # Agar ORM mem-flush perubahan sumber sebelum membaca view SQL.
    _depends = {
        "ub.stock.opname": ["tanggal", "status", "petugas_id", "validator_id", "currency_id", "persen_selisih"],
        "ub.stock.opname.line": ["opname_id", "bahan_id", "selisih_satuan", "harga_pokok", "selisih_rupiah",
                                 "is_berbeda"],
    }

    # Owner tidak membaca model ub.stock.opname; tautan ke dokumen hanya untuk Manajer.
    opname_id = fields.Many2one("ub.stock.opname", string="Stock Opname", readonly=True,
                                groups="unlimited_billiard.group_ub_manajer")
    tanggal = fields.Date(readonly=True)
    status = fields.Selection([("draf", "Draf"), ("menunggu_validasi", "Menunggu Validasi"),
                               ("tervalidasi", "Tervalidasi"), ("dikembalikan", "Dikembalikan")], readonly=True)
    petugas_id = fields.Many2one("res.users", string="Petugas", readonly=True)
    validator_id = fields.Many2one("res.users", string="Validator", readonly=True)
    bahan_id = fields.Many2one("product.product", string="Bahan", readonly=True)
    uom_id = fields.Many2one("uom.uom", string="Satuan", readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    selisih_satuan = fields.Float(digits="Product Unit of Measure", readonly=True)
    harga_pokok = fields.Monetary(readonly=True)
    selisih_rupiah = fields.Monetary(readonly=True)
    selisih_absolut = fields.Monetary(string="|Selisih Rupiah|", readonly=True)
    persen_selisih_opname = fields.Float(string="% Selisih Opname", digits=(16, 2), readonly=True,
                                         group_operator="max")

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW ub_laporan_selisih_opname AS (
                SELECT l.id, l.opname_id, o.tanggal, o.status, o.petugas_id, o.validator_id, l.bahan_id,
                       pt.uom_id, o.currency_id, l.selisih_satuan, l.harga_pokok, l.selisih_rupiah,
                       ABS(l.selisih_rupiah) AS selisih_absolut, o.persen_selisih AS persen_selisih_opname
                  FROM ub_stock_opname_line l
                  JOIN ub_stock_opname o ON o.id = l.opname_id
                  JOIN product_product pp ON pp.id = l.bahan_id
                  JOIN product_template pt ON pt.id = pp.product_tmpl_id
                 WHERE l.is_berbeda
            )
        """)

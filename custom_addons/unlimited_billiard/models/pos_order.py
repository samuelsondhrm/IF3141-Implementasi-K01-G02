from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_is_zero, float_round

from .akses import MANAJER

# R-07: setelah sesi kas ditutup, isi transaksi terkunci; koreksi lewat ub.koreksi.kas (kompensasi), bukan edit.
FIELD_TERKUNCI = {"lines", "payment_ids", "amount_total", "amount_paid", "amount_tax", "amount_return", "partner_id",
                  "date_order", "pricelist_id", "session_id", "user_id", "pos_reference", "fiscal_position_id"}


def cek_sesi_belum_tutup(records, sesi):
    if records.env.su:
        return
    if any(s.state == "closed" for s in sesi):
        raise UserError(_("Sesi kas sudah ditutup sehingga transaksinya terkunci. "
                          "Perbaikan dilakukan Manajer Operasional lewat Koreksi Sesi Kas."))


class PosOrder(models.Model):
    _inherit = "pos.order"

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        # Sesi meja dibuka sebelum pesanan tersimpan di server; kaitkan lewat referensi pesanan POS.
        for order in orders.filtered("pos_reference"):
            self.env["ub.sesi.meja"].sudo().search([("pos_reference", "=", order.pos_reference),
                                                    ("pos_order_id", "=", False)]).pos_order_id = order
        return orders

    def write(self, vals):
        if FIELD_TERKUNCI & set(vals):
            cek_sesi_belum_tutup(self, self.session_id)
        return super().write(vals)

    def unlink(self):
        if self.ub_mutasi_ids and not self.env.su:
            raise UserError(_("Pesanan yang sudah memotong bahan tidak dapat dihapus; batalkan pesanannya."))
        return super().unlink()

    # --- R-02: Simpan Pesanan ----------------------------------------------------------------------------------

    @api.model
    def ub_simpan_pesanan(self, order_data):
        """Aksi Simpan Pesanan dari layar POS. Baru mengembalikan sukses setelah pesanan dan mutasi bahan
        tersimpan di transaksi server yang sama (create_from_ui draft)."""
        if not isinstance(order_data, dict) or not order_data.get("uid"):
            raise UserError(_("Data pesanan tidak valid."))
        res = self.create_from_ui([{"id": order_data["uid"], "data": order_data}], draft=True)
        if not res:
            raise UserError(_("Pesanan %s sudah tidak berstatus draf; tidak ada yang disimpan.", order_data.get("name")))
        order = self.browse(res[0]["id"])
        return {
            "id": order.id,
            "pos_reference": order.pos_reference,
            "mutasi": [{"menu": m.product_id.display_name, "jenis": m.jenis, "qty": m.qty}
                       for m in order.ub_mutasi_ids.sorted("id")],
        }

    @api.model
    def _process_order(self, order, draft, existing_order):
        sesi = self.env["pos.session"].browse(order["data"]["pos_session_id"])
        if sesi.state == "opening_control":
            raise UserError(_("Isi kas awal (Opening Cash) sebelum mencatat transaksi pada sesi %s.", sesi.name))
        return super()._process_order(order, draft, existing_order)

    def _process_saved_order(self, draft):
        self.ensure_one()
        self._ub_validasi_baris()
        if draft:
            self._ub_sinkron_stok()
        else:
            self.env["ub.sesi.meja"]._cek_syarat_bayar(self)
            self._ub_cek_lunas()
        return super()._process_saved_order(draft)

    def _ub_validasi_baris(self):
        """FR-01/FR-13: menu harus tersedia, harga dari master. Harga/diskon di luar aturan hanya oleh Manajer
        dengan alasan, dan tercatat sekali di ub.audit.harga (UC-11 langkah 13)."""
        manajer = self.env.user.has_group(MANAJER) or self.env.user.has_group("point_of_sale.group_pos_manager")
        sewa = self.env.ref("unlimited_billiard.sewa_meja")
        pricelist = self.pricelist_id or self.config_id.pricelist_id
        Audit = self.env["ub.audit.harga"].sudo()
        for line in self.lines:
            if line.refunded_orderline_id or getattr(line, "is_reward_line", False) or line.product_id == sewa:
                continue
            if not line.product_id.available_in_pos or not line.product_id.sale_ok:
                raise UserError(_("Menu %s tidak tersedia untuk dijual.", line.product_id.display_name))
            harga = pricelist._get_product_price(line.product_id, line.qty or 1.0)
            if not float_compare(line.price_unit, harga, precision_rounding=self.currency_id.rounding) \
                    and float_is_zero(line.discount, precision_digits=2):
                continue
            kunci = {"order_id": self.id, "line_uuid": line.uuid, "harga_baru": line.price_unit,
                     "diskon": line.discount, "alasan": line.ub_alasan_harga}
            # Simpan/sinkron/bayar memanggil ulang validasi; baris yang sudah disetujui Manajer tidak dicatat ulang
            # (juga saat pembayaran diterima Admin).
            if line.ub_alasan_harga and Audit.search_count([(k, "=", v) for k, v in kunci.items()]):
                continue
            if not manajer:
                raise UserError(_("Harga/diskon %s berbeda dari master harga. Perubahan harga hanya oleh Manajer.",
                                  line.product_id.display_name))
            if not (line.ub_alasan_harga or "").strip():
                raise UserError(_("Isi alasan perubahan harga %s lewat tombol Alasan Harga.",
                                  line.product_id.display_name))
            Audit.create(dict(kunci, jenis="transaksi", aktor_id=self.env.uid, pricelist_id=pricelist.id,
                              pos_reference=self.pos_reference, produk_id=line.product_id.id, harga_master=harga))

    def _ub_cek_lunas(self):
        """R-12: pembayaran kurang ditolak (bawaan Odoo hanya mencatat log lalu tetap membuat picking)."""
        total = self.amount_total
        if self.config_id.cash_rounding and not (self.config_id.only_round_cash_method
                                                 and not any(p.payment_method_id.is_cash_count for p in self.payment_ids)):
            total = float_round(total, precision_rounding=self.config_id.rounding_method.rounding,
                                rounding_method=self.config_id.rounding_method.rounding_method)
            toleransi = self.config_id.rounding_method.rounding
        else:
            toleransi = self.currency_id.rounding
        if float_compare(self.amount_paid, total - toleransi / 2, precision_rounding=self.currency_id.rounding) < 0:
            raise UserError(_("Pembayaran pesanan %s kurang dari total tagihan.", self.pos_reference or self.name))

    def _create_order_picking(self):
        """Stok sudah dipotong per butir saat Simpan; saat lunas hanya selisih yang belum terpotong.
        Baris negatif (refund) tetap memakai jalur retur bawaan Odoo."""
        self.ensure_one()
        if self.shipping_date or not self._should_create_picking_real_time():
            return super()._create_order_picking()
        self._ub_sinkron_stok()
        negatif = self.lines.filtered(lambda l: l.product_id.type in ("product", "consu")
                                      and not self._ub_baris_stok(l) and l.qty < 0)
        if negatif:
            picking_type = self.config_id.picking_type_id
            pickings = self.env["stock.picking"]._create_picking_from_pos_order_lines(
                self._ub_tujuan().id, negatif, picking_type, self.partner_id)
            pickings.write({"pos_session_id": self.session_id.id, "pos_order_id": self.id, "origin": self.name})

    def action_pos_order_cancel(self):
        res = super().action_pos_order_cancel()
        self._ub_sinkron_stok(_("Pesanan dibatalkan"))
        return res

    @api.model
    def remove_from_ui(self, server_ids):
        """Pesanan draf yang sudah memotong bahan dibatalkan (bahan dikembalikan) dan disimpan untuk audit."""
        bermutasi = self.search([("id", "in", server_ids), ("state", "=", "draft"), ("ub_item_ids", "!=", False)])
        bermutasi.action_pos_order_cancel()
        bermutasi.payment_ids.sudo().unlink()
        return bermutasi.ids + super().remove_from_ui([i for i in server_ids if i not in bermutasi.ids])

    def action_pos_order_paid(self):
        res = super().action_pos_order_paid()
        self.env["ub.keanggotaan"]._buat_dari_pesanan(self)
        return res


class PosOrderLine(models.Model):
    _inherit = "pos.order.line"

    ub_sesi_meja_id = fields.Many2one("ub.sesi.meja", string="Sesi Meja", index=True, ondelete="restrict")
    ub_alasan_harga = fields.Char("Alasan Ubah Harga")

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        cek_sesi_belum_tutup(lines, lines.order_id.session_id)
        return lines

    def write(self, vals):
        cek_sesi_belum_tutup(self, self.order_id.session_id)
        return super().write(vals)

    def unlink(self):
        cek_sesi_belum_tutup(self, self.order_id.session_id)
        return super().unlink()

    def _export_for_ui(self, orderline):
        res = super()._export_for_ui(orderline)
        res["ub_sesi_meja_id"] = orderline.ub_sesi_meja_id.id
        res["ub_alasan_harga"] = orderline.ub_alasan_harga or ""
        return res


class PosPayment(models.Model):
    _inherit = "pos.payment"

    @api.model_create_multi
    def create(self, vals_list):
        payments = super().create(vals_list)
        cek_sesi_belum_tutup(payments, payments.session_id)
        return payments

    def write(self, vals):
        cek_sesi_belum_tutup(self, self.session_id)
        return super().write(vals)

    def unlink(self):
        cek_sesi_belum_tutup(self, self.session_id)
        return super().unlink()

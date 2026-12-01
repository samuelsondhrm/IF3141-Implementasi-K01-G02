import math

from odoo import _, api, fields, models
from odoo.exceptions import UserError

JENIS = [("dapat", "Poin Didapat"), ("tukar", "Poin Ditukar"), ("refund", "Koreksi Refund")]


class RiwayatPoin(models.Model):
    """FR-12: jejak perolehan/penukaran poin per transaksi (Odoo 17 tidak menyimpan riwayat poin, V-4)."""

    _name = "ub.riwayat.poin"
    _description = "Riwayat Poin Loyalitas"
    _order = "id desc"

    card_id = fields.Many2one("loyalty.card", string="Kartu", required=True, readonly=True, ondelete="cascade")
    partner_id = fields.Many2one(related="card_id.partner_id", store=True, string="Pelanggan")
    order_id = fields.Many2one("pos.order", string="Pesanan", readonly=True, ondelete="restrict",
                               groups="unlimited_billiard.group_ub_admin")
    transaksi = fields.Char(related="order_id.pos_reference", store=True, string="Transaksi")
    jenis = fields.Selection(JENIS, required=True, readonly=True)
    poin = fields.Float(readonly=True)
    saldo_setelah = fields.Float(readonly=True)
    waktu = fields.Datetime(default=fields.Datetime.now, readonly=True)


class PosOrder(models.Model):
    _inherit = "pos.order"

    ub_poin_dikonfirmasi = fields.Boolean(string="Poin Sudah Dibukukan", readonly=True, copy=False)

    def _ub_program_poin(self):
        return self.env.ref("unlimited_billiard.loyalty_poin_unlimited", raise_if_not_found=False)

    def _ub_poin_order(self):
        """(didapat, ditukar) menurut aturan M4: 1 poin per Rp10.000 Sewa Meja + F&B, dibulatkan ke bawah;
        parkir dan keanggotaan tidak dihitung; baris reward tidak menambah poin."""
        program = self._ub_program_poin()
        didapat = 0
        for rule in program.rule_ids.filtered(lambda r: r.reward_point_mode == "money"):
            baris = self.lines.filtered(lambda l: not l.is_reward_line
                                        and (not rule.product_ids or l.product_id in rule.product_ids))
            jumlah = sum(baris.mapped("price_subtotal_incl")) * rule.reward_point_amount
            didapat += int(math.copysign(math.floor(abs(jumlah) + 1e-9), jumlah))
        ditukar = sum(self.lines.filtered(lambda l: l.is_reward_line and l.reward_id.program_id == program)
                      .mapped("points_cost"))
        return didapat, ditukar

    def _ub_kartu(self, partner):
        program = self._ub_program_poin()
        return self.env["loyalty.card"].sudo().search([("partner_id", "=", partner.id),
                                                       ("program_id", "=", program.id)], limit=1)

    def _ub_kunci_kartu(self, kartu):
        if kartu:
            self.env.cr.execute("SELECT id FROM loyalty_card WHERE id IN %s FOR UPDATE", [tuple(kartu.ids)])
            kartu.invalidate_recordset(["points"])

    def _process_saved_order(self, draft):
        # Penukaran poin dicek ulang di server sebelum pesanan lunas tersimpan (49 poin < 50 ditolak).
        if not draft and self._ub_program_poin():
            didapat, ditukar = self._ub_poin_order()
            if ditukar:
                kartu = self._ub_kartu(self.partner_id)
                self._ub_kunci_kartu(kartu)
                if not kartu or kartu.points + max(didapat, 0) < ditukar:
                    raise UserError(_("Poin pelanggan tidak cukup untuk penukaran hadiah (butuh %(b)s, saldo %(s)s).",
                                      b=ditukar, s=kartu.points if kartu else 0))
        return super()._process_saved_order(draft)

    def confirm_coupon_programs(self, coupon_data):
        """Poin program Unlimited dihitung ulang di server (pembulatan ke bawah) dan dibukukan sekali per pesanan."""
        self.ensure_one()
        program = self._ub_program_poin()
        if not program:
            return super().confirm_coupon_programs(coupon_data)
        if self.state not in ("paid", "done", "invoiced"):
            raise UserError(_("Poin hanya dibukukan setelah pesanan lunas."))
        self.env.cr.execute("SELECT id FROM pos_order WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset(["ub_poin_dikonfirmasi"])
        coupon_data = {int(k): v for k, v in coupon_data.items()}
        kartu = self._ub_kartu(self.partner_id) if self.partner_id else self.env["loyalty.card"]
        self._ub_kunci_kartu(kartu)
        saldo_awal = kartu.points
        didapat, ditukar = (0, 0) if self.ub_poin_dikonfirmasi else self._ub_poin_order()
        if didapat < 0:  # refund: kurangi poin yang dulu didapat, saldo tidak boleh negatif
            didapat = -min(saldo_awal, -didapat)
        punya_entri = False
        for vals in coupon_data.values():
            if vals.get("program_id") == program.id:
                vals["points"] = 0 if punya_entri else didapat - ditukar
                punya_entri = True
        if not punya_entri and self.partner_id and (didapat or ditukar):
            coupon_data[kartu.id or -1] = {"program_id": program.id, "partner_id": self.partner_id.id,
                                           "points": didapat - ditukar}
        res = super().confirm_coupon_programs(coupon_data)
        kartu = kartu or self._ub_kartu(self.partner_id)
        if kartu and kartu.points < 0:
            raise UserError(_("Saldo poin tidak boleh negatif."))
        if not self.ub_poin_dikonfirmasi and kartu:
            Riwayat, saldo = self.env["ub.riwayat.poin"].sudo(), saldo_awal
            for jenis, poin in (("tukar", -ditukar), ("refund" if didapat < 0 else "dapat", didapat)):
                if poin:
                    saldo += poin
                    Riwayat.create({"card_id": kartu.id, "order_id": self.id, "jenis": jenis, "poin": poin,
                                    "saldo_setelah": saldo})
        self.sudo().ub_poin_dikonfirmasi = True
        return res

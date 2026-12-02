import logging
from datetime import datetime, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

from .akses import MANAJER

_logger = logging.getLogger(__name__)

# Nilai status mengikuti STD SesiMeja M4 (Gambar 1.1.g).
STATUS = [("berjalan", "Berjalan"), ("melewati_batas", "Melewati Batas"), ("selesai", "Selesai")]
JENIS_TARIF = [("open_table", "Open Table"), ("durasi_tetap", "Durasi Tetap")]

TZ = pytz.timezone("Asia/Jakarta")
# Batas jam tarif (FR-13, UC-04) dibaca dari pricelist ber-Aturan Sewa Meja (models/aturan_harga.py).
# Field yang boleh diubah Admin selama sesi berjalan (transfer meja, kaitkan pelanggan/pesanan).
FIELD_ADMIN_BERJALAN = {"meja_id", "partner_id", "pos_reference", "pos_order_id"}


class SesiMeja(models.Model):
    """D-09 SesiMeja (FR-08, FR-13). Biaya dipecah per segmen jam tarif (keputusan D-02)."""

    _name = "ub.sesi.meja"
    _description = "Sesi Meja Biliar"
    _inherit = ["mail.thread"]
    _order = "jam_mulai desc, id desc"

    meja_id = fields.Many2one("restaurant.table", string="Meja", required=True, tracking=True,
                              domain=[("name", "!=", "Kasir")])
    pos_order_id = fields.Many2one("pos.order", string="Pesanan", readonly=True, ondelete="set null")
    pos_reference = fields.Char(string="Referensi Pesanan POS", readonly=True, copy=False, tracking=True, index=True)
    partner_id = fields.Many2one("res.partner", string="Pelanggan", tracking=True)
    is_member = fields.Boolean(string="Tarif Member", compute="_compute_is_member", store=True, readonly=True)
    jam_mulai = fields.Datetime(string="Jam Mulai", required=True, default=fields.Datetime.now, readonly=True,
                                tracking=True)
    jam_selesai = fields.Datetime(string="Jam Selesai", readonly=True, tracking=True)
    jenis_tarif = fields.Selection(JENIS_TARIF, string="Jenis Tarif", required=True, default="open_table", tracking=True)
    durasi_dipesan = fields.Float(string="Durasi Dipesan (jam)", tracking=True)
    jam_batas = fields.Datetime(string="Batas Waktu", compute="_compute_jam_batas", store=True)
    durasi_menit = fields.Integer(string="Durasi (menit)", compute="_compute_biaya")
    pricelist_id = fields.Many2one("product.pricelist", string="Tarif Saat Mulai", compute="_compute_biaya")
    biaya_sewa = fields.Monetary(string="Biaya Sewa", compute="_compute_biaya")
    currency_id = fields.Many2one("res.currency", default=lambda self: self.env.company.currency_id, readonly=True)
    status = fields.Selection(STATUS, default="berjalan", required=True, readonly=True, tracking=True)
    dibuka_oleh = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    ditutup_oleh = fields.Many2one("res.users", readonly=True)
    segmen_ids = fields.One2many("ub.sesi.meja.segmen", "sesi_id", string="Rincian Tarif", readonly=True)
    pos_line_ids = fields.One2many("pos.order.line", "ub_sesi_meja_id", string="Baris Tagihan Sewa", readonly=True)
    belum_ditagih = fields.Boolean(string="Belum Ditagih", compute="_compute_belum_ditagih")

    def init(self):
        # Satu sesi aktif per meja dijaga DB, tidak hanya search di constraint Python (rawan race).
        self.env.cr.execute("""SELECT meja_id FROM ub_sesi_meja WHERE status != 'selesai'
                               GROUP BY meja_id HAVING count(*) > 1""")
        ganda = self.env.cr.fetchall()
        if ganda:
            _logger.error("Index sesi meja aktif tidak dipasang: meja %s punya >1 sesi aktif", ganda)
            return
        self.env.cr.execute("""CREATE UNIQUE INDEX IF NOT EXISTS ub_sesi_meja_aktif_unik
                               ON ub_sesi_meja (meja_id) WHERE status != 'selesai'""")

    @api.depends("partner_id")
    def _compute_is_member(self):
        # Status member dibekukan saat pelanggan dikaitkan, supaya kedaluwarsa di tengah sesi tidak mengubah tarif.
        for rec in self:
            rec.is_member = rec.partner_id.ub_status_member == "aktif"

    @api.depends("jam_mulai", "jenis_tarif", "durasi_dipesan")
    def _compute_jam_batas(self):
        for rec in self:
            tetap = rec.jenis_tarif == "durasi_tetap" and rec.jam_mulai
            rec.jam_batas = tetap and rec.jam_mulai + timedelta(hours=rec.durasi_dipesan)

    @api.depends("jam_mulai", "jam_selesai", "jenis_tarif", "durasi_dipesan", "is_member", "segmen_ids.biaya")
    def _compute_biaya(self):
        sewa = self.env.ref("unlimited_billiard.sewa_meja")
        aturan = self.env["product.pricelist"]._ub_aturan_aktif()
        for rec in self:
            mulai = _menit(rec.jam_mulai)
            selesai = _menit(rec.jam_selesai or fields.Datetime.now())
            rec.durasi_menit = max(0, int((selesai - mulai).total_seconds() // 60))
            if rec.segmen_ids:
                # Tagihan historis memakai tarif yang berlaku saat sesi ditutup (snapshot), bukan pricelist saat ini.
                rec.pricelist_id = rec.segmen_ids.sorted("mulai")[:1].pricelist_id
                rec.biaya_sewa = round(sum(rec.segmen_ids.mapped("biaya")))
                continue
            rec.pricelist_id = rec._pricelist_pada(mulai, aturan)
            rec.biaya_sewa = round(sum(s["biaya"] for s in rec._segmen(mulai, rec._akhir_tagih(mulai), sewa, aturan)))

    def _akhir_tagih(self, mulai):
        menit_ditagih = self.durasi_menit
        if self.jenis_tarif == "durasi_tetap":
            menit_ditagih = max(menit_ditagih, round(self.durasi_dipesan * 60))
        return mulai + timedelta(minutes=menit_ditagih)

    @api.depends("status", "pos_line_ids")
    def _compute_belum_ditagih(self):
        for rec in self:
            rec.belum_ditagih = rec.status == "selesai" and not rec.sudo().pos_line_ids

    def _pricelist_pada(self, waktu_utc, aturan):
        jam = pytz.utc.localize(waktu_utc).astimezone(TZ)
        return aturan._ub_pricelist_pada(jam.hour * 60 + jam.minute, self.is_member)

    def _segmen(self, mulai, selesai, sewa, aturan=None):
        """Pecah [mulai, selesai) per batas tarif WIB: menit segmen × tarif per jam ÷ 60 (D-02)."""
        if aturan is None:
            aturan = self.env["product.pricelist"]._ub_aturan_aktif()
        batas_jam = aturan._ub_batas_jam()
        hasil, t = [], mulai
        while t < selesai:
            batas = min(selesai, _batas_berikut(t, batas_jam))
            pricelist = self._pricelist_pada(t, aturan)
            # date=t: tarif terjadwal (date_start item = berlaku_sejak D-15) dihormati per segmen.
            tarif = pricelist._get_product_price(sewa, 1.0, date=t)
            menit = (batas - t).total_seconds() / 60
            hasil.append({"mulai": t, "selesai": batas, "menit": menit, "pricelist_id": pricelist.id,
                          "tarif_per_jam": tarif, "biaya": menit * tarif / 60})
            t = batas
        return hasil

    def _ub_snapshot(self):
        sewa = self.env.ref("unlimited_billiard.sewa_meja")
        for rec in self.filtered(lambda r: r.jam_selesai and not r.segmen_ids):
            mulai = _menit(rec.jam_mulai)
            rec.sudo().segmen_ids = [fields.Command.create(s) for s in rec._segmen(mulai, rec._akhir_tagih(mulai), sewa)]

    @api.depends("meja_id", "jam_mulai")
    def _compute_display_name(self):
        for rec in self:
            mulai = fields.Datetime.context_timestamp(rec, rec.jam_mulai).strftime("%d/%m %H:%M") if rec.jam_mulai else ""
            rec.display_name = "%s · %s" % (rec.meja_id.name or "", mulai)

    @api.constrains("meja_id", "status")
    def _check_meja_kosong(self):
        for rec in self.filtered(lambda r: r.status != "selesai"):
            if self.search_count([("meja_id", "=", rec.meja_id.id), ("status", "!=", "selesai"), ("id", "!=", rec.id)]):
                raise ValidationError(_("%s masih memiliki sesi yang berjalan.", rec.meja_id.name))

    @api.constrains("jenis_tarif", "durasi_dipesan")
    def _check_durasi(self):
        if any(rec.jenis_tarif == "durasi_tetap" and rec.durasi_dipesan <= 0 for rec in self):
            raise ValidationError(_("Isi durasi yang dipesan untuk tarif durasi tetap."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and not self.env.user.has_group(MANAJER):
            for vals in vals_list:
                if {"jam_mulai", "jam_selesai", "status", "ditutup_oleh", "dibuka_oleh"} & set(vals):
                    raise UserError(_("Jam mulai dicatat otomatis saat sesi dibuka; hanya Manajer yang dapat mengoreksi."))
        for vals in vals_list:
            # Pesan ramah sebelum index unik DB (penjaga race) menolak.
            if vals.get("status", "berjalan") != "selesai" and vals.get("meja_id") and self.sudo().search_count(
                    [("meja_id", "=", vals["meja_id"]), ("status", "!=", "selesai")]):
                meja = self.env["restaurant.table"].browse(vals["meja_id"])
                raise ValidationError(_("%s masih memiliki sesi yang berjalan.", meja.name))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if any(r.status == "selesai" for r in self) and set(vals) - {"pos_order_id"}:
                raise UserError(_("Sesi meja yang sudah selesai terkunci."))
            if set(vals) - FIELD_ADMIN_BERJALAN and not self.env.user.has_group(MANAJER):
                raise UserError(_("Jam, tarif, dan status sesi hanya berubah lewat tombol Mulai/Selesai Sesi. "
                                  "Koreksi dilakukan Manajer Operasional."))
        res = super().write(vals)
        if vals.get("status") == "selesai":
            self._ub_snapshot()
        return res

    def action_selesai(self):
        """Tutup sesi; biaya akhir dibekukan oleh jam_selesai dan rincian segmen tarif."""
        for rec in self:
            if rec.status == "selesai":
                raise UserError(_("Sesi %s sudah selesai.", rec.display_name))
        # sudo: Admin tidak boleh menulis jam/status bebas, tetapi tombol Selesai mencatat aktor aslinya.
        self.sudo().write({"jam_selesai": fields.Datetime.now(), "ditutup_oleh": self.env.user.id, "status": "selesai"})
        return True

    # --- RPC dari tombol Sesi Meja di layar POS (static/src/sesi_meja_button.js) ---

    @api.model
    def _pos_cari(self, pos_reference, meja_id):
        # Cari lewat referensi pesanan dulu, supaya sesi tetap ditemukan setelah pesanan di-Transfer ke meja lain.
        # Fallback per meja hanya untuk sesi yang dibuka dari backend (belum punya referensi pesanan), supaya
        # pesanan lain di meja yang sama tidak bisa menutup/menagih sesi milik pesanan lain.
        domain = [("status", "!=", "selesai")]
        return (self.search(domain + [("pos_reference", "=", pos_reference)], limit=1)
                or self.search(domain + [("meja_id", "=", meja_id), ("pos_reference", "=", False)], limit=1))

    def _keterangan(self):
        self.ensure_one()

        def jam(dt):
            return fields.Datetime.context_timestamp(self, dt).strftime("%H:%M")

        rincian = "; ".join("%s–%s %s %s/jam" % (jam(s.mulai), jam(s.selesai), s.pricelist_id.name,
                                                 "{:,.0f}".format(s.tarif_per_jam).replace(",", "."))
                            for s in self.segmen_ids.sorted("mulai"))
        return _("%(meja)s · %(mulai)s–%(selesai)s (%(menit)s menit) · %(rincian)s", meja=self.meja_id.name,
                 mulai=jam(self.jam_mulai), selesai=jam(self.jam_selesai), menit=self.durasi_menit, rincian=rincian)

    def _ub_rincian(self):
        """UC-09 langkah 8: rincian per periode tarif. Sesi selesai memakai snapshot segmen; sesi berjalan
        dihitung sampai menit ini."""
        self.ensure_one()

        def jam(dt):
            return fields.Datetime.context_timestamp(self, dt).strftime("%H:%M")

        if self.segmen_ids:
            segmen = [{"mulai": s.mulai, "selesai": s.selesai, "menit": s.menit, "pricelist": s.pricelist_id,
                       "tarif_per_jam": s.tarif_per_jam, "biaya": s.biaya} for s in self.segmen_ids.sorted("mulai")]
        else:
            mulai = _menit(self.jam_mulai)
            segmen = [dict(s, pricelist=self.env["product.pricelist"].sudo().browse(s["pricelist_id"])) for s in
                      self._segmen(mulai, self._akhir_tagih(mulai), self.env.ref("unlimited_billiard.sewa_meja"))]
        return [{"mulai": jam(s["mulai"]), "selesai": jam(s["selesai"]), "menit": round(s["menit"]),
                 "tarif": s["pricelist"].name, "tarif_per_jam": s["tarif_per_jam"], "biaya": round(s["biaya"])}
                for s in segmen]

    def _pos_data(self):
        self.ensure_one()
        rincian = self._ub_rincian()
        data = {
            "id": self.id, "status": self.status, "jenis_tarif": self.jenis_tarif,
            "jam_mulai": fields.Datetime.to_string(self.jam_mulai), "durasi_menit": self.durasi_menit,
            "biaya_sewa": self.biaya_sewa, "tarif": self.pricelist_id.name, "is_member": self.is_member,
            "belum_ditagih": self.belum_ditagih, "partner_id": self.partner_id.id,
            "rincian": rincian, "menit_ditagih": sum(r["menit"] for r in rincian),
        }
        if self.status == "selesai":
            data.update(product_id=self.env.ref("unlimited_billiard.sewa_meja").id, keterangan=self._keterangan())
        return data

    @api.model
    def pos_status(self, pos_reference, meja_id):
        sesi = self._pos_cari(pos_reference, meja_id)
        if not sesi and pos_reference:
            # Sesi sudah ditutup tetapi baris sewanya belum sampai di pesanan (mis. koneksi putus setelah tutup).
            sesi = self.search([("status", "=", "selesai"), ("pos_reference", "=", pos_reference)]) \
                .filtered("belum_ditagih")[:1]
        return sesi._pos_data() if sesi else False

    @api.model
    def pos_status_meja(self):
        """Status turunan Meja (D-07 /status) untuk denah POS: {meja_id: data sesi aktif}."""
        return {sesi.meja_id.id: sesi._pos_data() for sesi in self.search([("status", "!=", "selesai")])}

    @api.model
    def pos_mulai(self, meja_id, pos_reference, partner_id=False, jenis_tarif="open_table", durasi_dipesan=0):
        meja = self.env["restaurant.table"].browse(int(meja_id)).exists()
        if not meja or meja.name == "Kasir":
            raise UserError(_("Meja tidak valid untuk sesi biliar."))
        if partner_id and not self.env["res.partner"].browse(int(partner_id)).exists():
            partner_id = False
        order = self.env["pos.order"].search([("pos_reference", "=", pos_reference)], limit=1)
        lama = self.search([("meja_id", "=", meja.id), ("status", "!=", "selesai")], limit=1)
        if lama and lama.pos_reference and lama.pos_reference != pos_reference and not (
                lama.pos_order_id or self.env["pos.order"].search([("pos_reference", "=", lama.pos_reference)])).lines:
            # Sesi yatim: pesanan asalnya ditinggalkan tanpa butir (kembali ke denah). Sesi diikutkan ke pesanan
            # baru dengan jam mulai tetap, agar waktu main yang sudah berjalan tetap ditagih.
            lama.write({"pos_reference": pos_reference, "pos_order_id": order.id,
                        "partner_id": lama.partner_id.id or partner_id})
            return lama._pos_data()
        sesi = self.create({
            "meja_id": meja.id, "pos_reference": pos_reference, "partner_id": partner_id,
            "jenis_tarif": jenis_tarif, "durasi_dipesan": durasi_dipesan, "pos_order_id": order.id,
        })
        return sesi._pos_data()

    def pos_selesai(self, meja_id, pos_reference, partner_id=False):
        """Tutup sesi dan kembalikan baris Sewa Meja untuk pesanan (aturan 5). Idempoten: panggilan ulang
        setelah sesi tertutup mengembalikan data yang sama tanpa menutup ulang."""
        self.ensure_one()
        if self.pos_reference and self.pos_reference != pos_reference:
            raise UserError(_("Sesi ini milik pesanan lain (%s).", self.pos_reference))
        if self.status != "selesai":
            vals = {"meja_id": meja_id, "pos_reference": pos_reference}
            if partner_id and not self.partner_id:
                vals["partner_id"] = partner_id
            self.write(vals)
            self.action_selesai()
        return self._pos_data()

    @api.model
    def _cek_syarat_bayar(self, order):
        """R-08/R-12: pesanan tidak sah dibayar bila sesinya masih berjalan, sewa belum/berlebih ditagih,
        atau harga baris sewa berbeda dari biaya sesi."""
        sewa = self.env.ref("unlimited_billiard.sewa_meja")
        domain = [("pos_order_id", "=", order.id)]
        if order.pos_reference:
            domain = ["|", ("pos_reference", "=", order.pos_reference)] + domain
        sesi = self.sudo().search(domain)
        berjalan = sesi.filtered(lambda s: s.status != "selesai")
        if berjalan:
            raise UserError(_("Selesaikan sesi %s sebelum pembayaran.", ", ".join(berjalan.mapped("display_name"))))
        baris_sewa = order.lines.filtered(lambda l: l.product_id == sewa and not l.refunded_orderline_id)
        for line in baris_sewa:
            if line.ub_sesi_meja_id not in sesi:
                raise UserError(_("Baris Sewa Meja harus berasal dari tombol Selesai Sesi pesanan ini."))
        for s in sesi:
            lines = baris_sewa.filtered(lambda l: l.ub_sesi_meja_id == s)
            if len(lines) != 1:
                raise UserError(_("Sewa sesi %s harus ditagih tepat satu kali.", s.display_name))
            if float_compare(lines.price_subtotal_incl, s.biaya_sewa, precision_rounding=order.currency_id.rounding):
                raise UserError(_("Harga sewa %s tidak sama dengan biaya sesi.", s.display_name))

    @api.model
    def _cron_melewati_batas(self):
        self.search([("status", "=", "berjalan"), ("jenis_tarif", "=", "durasi_tetap"),
                     ("jam_batas", "<", fields.Datetime.now())]).status = "melewati_batas"


class SesiMejaSegmen(models.Model):
    """Rincian tarif yang berlaku saat sesi ditutup; perubahan pricelist tidak mengubah tagihan historis."""

    _name = "ub.sesi.meja.segmen"
    _description = "Rincian Tarif Sesi Meja"
    _order = "mulai"

    sesi_id = fields.Many2one("ub.sesi.meja", required=True, ondelete="cascade", index=True)
    mulai = fields.Datetime(required=True)
    selesai = fields.Datetime(required=True)
    menit = fields.Float(digits=(16, 2))
    pricelist_id = fields.Many2one("product.pricelist", string="Tarif")
    tarif_per_jam = fields.Float(digits=(16, 2))
    biaya = fields.Float(digits=(16, 2))


def _menit(dt):
    return dt.replace(second=0, microsecond=0)


def _batas_berikut(waktu_utc, batas_jam):
    """Batas tarif lokal berikutnya (jam dari _ub_batas_jam, mis. 00.00, 10.30, 14.30, 19.00) setelah waktu_utc,
    dalam UTC naif."""
    lokal = pytz.utc.localize(waktu_utc).astimezone(TZ)
    for hari in (0, 1):
        tanggal = lokal.date() + timedelta(days=hari)
        for jam in batas_jam:
            kandidat = TZ.localize(datetime.combine(tanggal, jam))
            if kandidat > lokal:
                return kandidat.astimezone(pytz.utc).replace(tzinfo=None)
    raise AssertionError("unreachable")

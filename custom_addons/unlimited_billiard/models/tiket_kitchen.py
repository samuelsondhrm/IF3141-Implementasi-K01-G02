import base64
import io
import json

from PIL import Image, ImageDraw

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .akses import ADMIN, KITCHEN, cek_peran

STATUS_KIRIM = [("belum_terkirim", "Belum Terkirim"), ("terkirim", "Terkirim"), ("gagal", "Gagal Terkirim")]
STATUS_OLAH = [("belum_diolah", "Belum Diolah"), ("diolah", "Sudah Diolah"), ("tidak_perlu", "Tidak Perlu Diolah")]
UKURAN_MAKS = 2 * 1024 * 1024  # tiket JPEG hasil render POS jauh di bawah ini


class TiketKitchen(models.Model):
    """R-03 / FR-02, UC-08: tiket pesanan ke Kitchen. Printer disimulasikan (gambar disimpan sebagai lampiran);
    status kirim dan kondisi olah terpisah, dan pencetakan tidak pernah memotong stok."""

    _name = "ub.tiket.kitchen"
    _description = "Tiket Kitchen"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(string="Nomor Tiket", readonly=True, default="/", copy=False)
    pos_order_id = fields.Many2one("pos.order", string="Pesanan", readonly=True, ondelete="restrict", index=True)
    pos_reference = fields.Char(string="Referensi Pesanan", readonly=True, index=True)
    meja = fields.Char(readonly=True)
    printer_id = fields.Many2one("pos.printer", string="Printer", readonly=True, ondelete="set null")
    line_ids = fields.One2many("ub.tiket.kitchen.line", "tiket_id", string="Butir", readonly=True)
    kunci = fields.Char(readonly=True, index=True, help="Sidik isi tiket untuk kirim ulang yang aman.")
    status_kirim = fields.Selection(STATUS_KIRIM, default="belum_terkirim", required=True, readonly=True, tracking=True)
    percobaan = fields.Integer(string="Percobaan Kirim", readonly=True)
    waktu_kirim = fields.Datetime(readonly=True)
    dikirim_oleh = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    is_cetak_ulang = fields.Boolean(string="Cetak Ulang", readonly=True)
    tiket_asal_id = fields.Many2one("ub.tiket.kitchen", string="Tiket Asal", readonly=True, ondelete="restrict")
    status_olah = fields.Selection(STATUS_OLAH, default="belum_diolah", required=True, readonly=True, tracking=True)
    waktu_olah = fields.Datetime(readonly=True)
    diolah_oleh = fields.Many2one("res.users", readonly=True)
    gambar_id = fields.Many2one("ir.attachment", string="Gambar Tiket", readonly=True)
    gambar = fields.Binary(related="gambar_id.datas", string="Tiket")

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_("Tiket Kitchen dibuat dari tombol Order di layar POS."))
        for vals in vals_list:
            vals["name"] = self.env["ir.sequence"].sudo().next_by_code("ub.tiket.kitchen") or "/"
        return super().create(vals_list)

    def write(self, vals):
        # Status terkirim/olah hanya ditetapkan oleh server (setelah gambar tersimpan / konfirmasi Kitchen).
        if not self.env.su and (set(vals) - {"percobaan", "status_kirim"} or vals.get("status_kirim", "gagal") != "gagal"):
            raise UserError(_("Status tiket Kitchen tidak dapat diubah langsung."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_("Tiket Kitchen adalah jejak pesanan dan tidak dapat dihapus."))
        return super().unlink()

    # --- dari layar POS ------------------------------------------------------------------------------------------

    @api.model
    def pos_buat_tiket(self, pos_reference, printer_id, perubahan, meja=False):
        """Catat tiket sebelum gambar dikirim ke printer. perubahan = [{line_uuid, product_id, name, quantity,
        note, jenis: 'baru'|'batal'}]. Tiket yang sama dan belum terkirim dipakai ulang (retry aman)."""
        cek_peran(self.env, ADMIN, pesan=_("Hanya Admin yang mengirim tiket ke Kitchen."))
        if not isinstance(perubahan, list) or not perubahan or not all(isinstance(p, dict) for p in perubahan):
            raise UserError(_("Isi tiket tidak valid."))
        printer = self.env["pos.printer"].browse(int(printer_id)).exists()
        order = self.env["pos.order"].search([("pos_reference", "=", pos_reference)], order="id desc", limit=1)
        if not printer or not order:
            raise UserError(_("Simpan pesanan terlebih dahulu sebelum mengirim tiket ke Kitchen."))
        baris = [{
            "line_uuid": str(p.get("line_uuid") or ""), "product_id": int(p["product_id"]),
            "nama": str(p.get("name") or ""), "qty": abs(float(p.get("quantity") or 0)),
            "catatan": str(p.get("note") or ""), "jenis": "batal" if p.get("jenis") == "batal" else "baru",
        } for p in perubahan]
        kunci = json.dumps([order.id, printer.id, sorted(baris, key=lambda b: (b["line_uuid"], b["jenis"]))],
                           sort_keys=True)
        tiket = self.search([("kunci", "=", kunci), ("status_kirim", "!=", "terkirim"), ("is_cetak_ulang", "=", False)],
                            limit=1)
        if not tiket:
            tiket = self.sudo().create({
                "pos_order_id": order.id, "pos_reference": pos_reference, "printer_id": printer.id, "meja": meja,
                "kunci": kunci, "line_ids": [fields.Command.create(b) for b in baris],
                "status_olah": "belum_diolah" if any(b["jenis"] == "baru" for b in baris) else "tidak_perlu",
            })
        tiket = tiket.with_env(self.env)
        tiket.percobaan += 1
        return {"id": tiket.id, "name": tiket.name}

    @api.model
    def pos_tandai_gagal(self, tiket_id):
        tiket = self.browse(int(tiket_id)).exists()
        if tiket and tiket.status_kirim != "terkirim":
            tiket.status_kirim = "gagal"
        return True

    def _simpan_gambar(self, jpeg_b64):
        """Dipanggil controller printer setelah validasi; tiket ditandai terkirim hanya jika lampiran tersimpan."""
        self.ensure_one()
        gambar = self.env["ir.attachment"].create({
            "name": "%s%s.jpg" % (self.name, " (CETAK ULANG)" if self.is_cetak_ulang else ""),
            "datas": jpeg_b64, "mimetype": "image/jpeg", "res_model": self._name, "res_id": self.id,
        })
        self.sudo().write({"gambar_id": gambar.id, "status_kirim": "terkirim", "waktu_kirim": fields.Datetime.now()})
        return gambar

    # --- aksi backend --------------------------------------------------------------------------------------------

    def action_cetak_ulang(self):
        """Cetak ulang bertanda: tiket baru yang merujuk tiket asal, gambar diberi cap CETAK ULANG.
        Tidak memanggil sinkron stok sama sekali."""
        cek_peran(self.env, ADMIN, pesan=_("Hanya Admin yang dapat mencetak ulang tiket."))
        baru = self.browse()
        for asal in self:
            if not asal.gambar_id:
                raise UserError(_("Tiket %s belum pernah terkirim; kirim ulang dari layar POS.", asal.name))
            tiket = self.sudo().create({
                "pos_order_id": asal.pos_order_id.id, "pos_reference": asal.pos_reference, "meja": asal.meja,
                "printer_id": asal.printer_id.id, "is_cetak_ulang": True, "tiket_asal_id": asal.id,
                "status_olah": "tidak_perlu", "percobaan": 1,
                "line_ids": [fields.Command.create({k: l[k] for k in ("line_uuid", "nama", "qty", "catatan", "jenis")}
                                                   | {"product_id": l.product_id.id}) for l in asal.line_ids],
            })
            tiket._simpan_gambar(_cap_cetak_ulang(asal.gambar_id.datas, tiket.name))
            baru |= tiket.with_env(self.env)
        return {"type": "ir.actions.act_window", "res_model": self._name, "view_mode": "form", "res_id": baru[:1].id}

    def action_tandai_diolah(self):
        """Kitchen mengonfirmasi butir tiket sudah diolah; setelah ini pembatalan tidak mengembalikan bahan."""
        cek_peran(self.env, KITCHEN, pesan=_("Hanya Kitchen yang mengonfirmasi kondisi olah."))
        for tiket in self:
            if tiket.status_olah != "belum_diolah":
                raise UserError(_("Tiket %s tidak menunggu konfirmasi olah.", tiket.name))
            # sudo terbatas: Kitchen tidak punya akses pesanan POS, hanya memperbarui posisi olah butirnya.
            items = {i.line_uuid: i for i in tiket.sudo().pos_order_id.ub_item_ids}
            for line in tiket.line_ids.filtered(lambda l: l.jenis == "baru"):
                if line.line_uuid in items:
                    items[line.line_uuid]._tambah_diolah(line.qty)
            tiket.sudo().write({"status_olah": "diolah", "waktu_olah": fields.Datetime.now(),
                                "diolah_oleh": self.env.user.id})


class TiketKitchenLine(models.Model):
    _name = "ub.tiket.kitchen.line"
    _description = "Butir Tiket Kitchen"

    tiket_id = fields.Many2one("ub.tiket.kitchen", required=True, ondelete="cascade", index=True)
    line_uuid = fields.Char(string="UUID Baris")
    product_id = fields.Many2one("product.product", string="Menu", required=True)
    nama = fields.Char()
    qty = fields.Float(digits="Product Unit of Measure")
    catatan = fields.Char()
    jenis = fields.Selection([("baru", "Baru/Tambahan"), ("batal", "Batal/Pengurangan")], required=True)


def validasi_jpeg(data_b64):
    """Kembalikan base64 bersih bila isinya JPEG ≤ 2 MB; None bila tidak valid."""
    if not isinstance(data_b64, str) or len(data_b64) > UKURAN_MAKS * 4 // 3 + 4:
        return None
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (ValueError, TypeError):
        return None
    if not raw.startswith(b"\xff\xd8") or len(raw) > UKURAN_MAKS:
        return None
    return data_b64


def _cap_cetak_ulang(datas, nomor):
    """Tanda cetak ulang terlihat pada gambar tiket itu sendiri, bukan hanya flag tersembunyi."""
    img = Image.open(io.BytesIO(base64.b64decode(datas))).convert("RGB")
    tinggi = max(28, img.height // 12)
    hasil = Image.new("RGB", (img.width, img.height + tinggi), "white")
    hasil.paste(img, (0, tinggi))
    gambar = ImageDraw.Draw(hasil)
    gambar.rectangle([0, 0, img.width, tinggi], fill="black")
    gambar.text((8, tinggi // 4), "*** CETAK ULANG %s ***" % nomor, fill="white")
    out = io.BytesIO()
    hasil.save(out, format="JPEG")
    return base64.b64encode(out.getvalue())

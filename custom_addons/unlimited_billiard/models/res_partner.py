import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .akses import ADMIN, KITCHEN, OWNER
from .keanggotaan import hari_ini_wib

_logger = logging.getLogger(__name__)

STATUS_MEMBER = [("bukan_member", "Bukan Member"), ("aktif", "Aktif"), ("kedaluwarsa", "Kedaluwarsa")]
# Field identitas yang dikosongkan saat anonimisasi (FR-12 op. 8). Transaksi dan nilai nonidentitas tetap.
FIELD_PII = ["phone", "mobile", "email", "street", "street2", "city", "zip", "vat", "website", "function",
             "comment", "barcode", "ref"]
# FR-14 (D6): kontak pelanggan yang tidak boleh dibaca Owner/Kitchen; nama tetap terbaca untuk laporan.
FIELD_KONTAK = set(FIELD_PII) | {"ub_telepon_normal", "email_formatted", "email_normalized", "phone_sanitized",
                                 "phone_mobile_search", "contact_address"}


def normalisasi_ponsel(nomor):
    """'+62 812-1111-2003' / '62812...' / '0812 1111 2003' → '081211112003'."""
    digit = re.sub(r"\D", "", nomor or "")
    if digit.startswith("62"):
        digit = "0" + digit[2:]
    elif digit.startswith("8"):
        digit = "0" + digit
    return digit or False


class ResPartner(models.Model):
    """D-13 Pelanggan (FR-12): persetujuan data, nomor ponsel unik, anonimisasi, dan status member."""

    _inherit = "res.partner"

    ub_persetujuan_data = fields.Boolean(string="Persetujuan Data Pribadi", tracking=True)
    ub_tgl_persetujuan = fields.Datetime(string="Tanggal Persetujuan", readonly=True)
    ub_persetujuan_oleh = fields.Many2one("res.users", string="Persetujuan Dicatat Oleh", readonly=True)
    ub_persetujuan_promosi = fields.Boolean(string="Bersedia Menerima Promosi", tracking=True)
    ub_is_anonim = fields.Boolean(string="Dianonimkan", readonly=True, copy=False)
    ub_telepon_normal = fields.Char(string="Ponsel (normal)", compute="_compute_ub_telepon_normal", store=True,
                                    index=True)
    ub_duplikat_legacy = fields.Boolean(string="Duplikat Ponsel (data lama)", readonly=True,
                                        help="Ditandai saat upgrade; diselesaikan manual oleh Manajer, tidak digabung otomatis.")
    ub_keanggotaan_ids = fields.One2many("ub.keanggotaan", "partner_id", string="Riwayat Keanggotaan")
    ub_status_member = fields.Selection(STATUS_MEMBER, string="Status Member", compute="_compute_ub_status_member",
                                        store=True)

    @api.model
    def _ub_pasang_index_ponsel(self):
        """Dipanggil data/cron.xml setiap install/upgrade, setelah nilai ub_telepon_normal terhitung.
        Unik di DB (aman terhadap create bersamaan) hanya untuk pelanggan perorangan; vendor/perusahaan,
        kontak anak, dan duplikat lama yang sudah ditandai tidak ikut."""
        self.env.flush_all()
        self._ub_tandai_duplikat_legacy()
        self.env.flush_all()
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS res_partner_ub_telepon_pelanggan_unik
                ON res_partner (ub_telepon_normal)
             WHERE ub_telepon_normal IS NOT NULL AND is_company IS NOT TRUE AND parent_id IS NULL
               AND active IS TRUE AND ub_duplikat_legacy IS NOT TRUE
        """)

    @api.depends("phone", "mobile")
    def _compute_ub_telepon_normal(self):
        for partner in self:
            partner.ub_telepon_normal = normalisasi_ponsel(partner.mobile or partner.phone)

    @api.depends("ub_keanggotaan_ids.status", "ub_keanggotaan_ids.tgl_mulai", "ub_keanggotaan_ids.tgl_berakhir")
    def _compute_ub_status_member(self):
        # Berdasarkan tanggal nyata, bukan record terakhir (perpanjangan bisa bertanggal di masa depan).
        hari_ini = hari_ini_wib()
        for partner in self:
            anggota = partner.ub_keanggotaan_ids
            if any(k.tgl_mulai <= hari_ini <= k.tgl_berakhir for k in anggota):
                partner.ub_status_member = "aktif"
            elif anggota.filtered(lambda k: k.tgl_mulai <= hari_ini):
                partner.ub_status_member = "kedaluwarsa"
            else:
                partner.ub_status_member = "bukan_member"

    def _ub_adalah_pelanggan(self, vals):
        """Pelanggan = perorangan tanpa induk, bukan pemasok, bukan akun pengguna, dengan nomor ponsel."""
        return (not vals.get("is_company") and not vals.get("parent_id") and not vals.get("supplier_rank")
                and not self.env.context.get("ub_bukan_pelanggan")
                and self.env.context.get("res_partner_search_mode") != "supplier"
                and (self.env.context.get("ub_pelanggan") or vals.get("phone") or vals.get("mobile")))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # UC-13: semua jalur pendaftaran pelanggan (menu Pelanggan, POS, impor/API) wajib persetujuan.
            if self._ub_adalah_pelanggan(vals) and not vals.get("ub_persetujuan_data"):
                raise ValidationError(_("Pelanggan harus menyetujui pemrosesan data pribadi sebelum disimpan."))
            if vals.get("ub_persetujuan_data"):
                vals.setdefault("ub_tgl_persetujuan", fields.Datetime.now())
                vals.setdefault("ub_persetujuan_oleh", self.env.uid)
            self._ub_cek_tanda_anonim(vals)
            if not vals.get("is_company") and not vals.get("parent_id"):
                self._ub_cek_ponsel_unik(vals.get("mobile") or vals.get("phone"))
        return super().create(vals_list)

    def write(self, vals):
        self._ub_cek_tanda_anonim(vals)
        if vals.get("ub_persetujuan_data"):
            vals.setdefault("ub_tgl_persetujuan", fields.Datetime.now())
            vals.setdefault("ub_persetujuan_oleh", self.env.uid)
        if any(self.mapped("ub_is_anonim")) and set(vals) & set(FIELD_PII + ["name"]) and not self.env.su:
            raise UserError(_("Data pelanggan yang sudah dianonimkan tidak dapat diisi kembali."))
        if {"phone", "mobile"} & set(vals):
            for partner in self.filtered(lambda p: not p.is_company and not p.parent_id and not p.ub_duplikat_legacy):
                partner._ub_cek_ponsel_unik(vals.get("mobile", partner.mobile) or vals.get("phone", partner.phone),
                                            partner.id)
        return super().write(vals)

    @api.model
    def _ub_cek_tanda_anonim(self, vals):
        # FR-12 (D15): status anonim hanya diubah _ub_anonimkan (sudo) setelah permintaan disetujui Manajer.
        if "ub_is_anonim" in vals and not self.env.su:
            raise AccessError(_("Anonimisasi harus melalui Permintaan Anonimisasi yang disetujui Manajer Operasional."))

    @api.model
    def _ub_kontak_tertutup(self):
        user = self.env.user
        return not self.env.su and not user.has_group(ADMIN) and (user.has_group(OWNER) or user.has_group(KITCHEN))

    def check_field_access_rights(self, operation, field_names):
        hasil = super().check_field_access_rights(operation, field_names)
        if operation != "read" or not self._ub_kontak_tertutup():
            return hasil
        if field_names and FIELD_KONTAK.intersection(field_names) and not self.env.context.get("ub_prefetch"):
            raise AccessError(_("Owner dan Kitchen tidak dapat membaca kontak pelanggan."))
        return [f for f in hasil if f not in FIELD_KONTAK]

    def _fetch_field(self, field):
        # Membaca satu kolom ikut mem-prefetch kolom lain (mis. user.tz saat login browser); kolom kontak di prefetch
        # dilewati, bukan ditolak. Kolom kontak yang diminta langsung tetap ditolak.
        if field.name in FIELD_KONTAK or not self._ub_kontak_tertutup():
            return super()._fetch_field(field)
        return super(ResPartner, self.with_context(ub_prefetch=True))._fetch_field(field)

    def _export_rows(self, fields, *args, **kwargs):
        # Ekspor membaca nilai langsung (juga lewat relasi, mis. partner_id/phone), tidak lewat read().
        if self._ub_kontak_tertutup() and FIELD_KONTAK.intersection(path[0] for path in fields if path):
            raise AccessError(_("Owner dan Kitchen tidak dapat membaca kontak pelanggan."))
        return super()._export_rows(fields, *args, **kwargs)

    @api.model
    def _ub_cek_ponsel_unik(self, nomor, kecuali=False):
        """Pesan ramah sebelum index unik DB menolak; index tetap jadi penjaga terakhir untuk race."""
        normal = normalisasi_ponsel(nomor)
        if not normal:
            return
        lain = self.sudo().with_context(active_test=True).search([
            ("ub_telepon_normal", "=", normal), ("is_company", "=", False), ("parent_id", "=", False),
            ("ub_duplikat_legacy", "=", False), ("id", "!=", kecuali)], limit=1)
        if lain:
            raise ValidationError(_("Nomor ponsel %(no)s sudah terdaftar atas pelanggan lain (%(ref)s). "
                                    "Cari pelanggan yang ada alih-alih mendaftar ulang.", no=nomor, ref=lain.display_name))

    @api.model
    def _ub_tandai_duplikat_legacy(self):
        """Dipanggil migrasi: tandai (bukan gabung/hapus) pelanggan lama yang ponselnya sama."""
        self.env.cr.execute("""
            SELECT ub_telepon_normal, array_agg(id ORDER BY id) FROM res_partner
             WHERE ub_telepon_normal IS NOT NULL AND is_company IS NOT TRUE AND parent_id IS NULL AND active
             GROUP BY ub_telepon_normal HAVING count(*) > 1
        """)
        for nomor, ids in self.env.cr.fetchall():
            self.browse(ids[1:]).sudo().write({"ub_duplikat_legacy": True})
            _logger.warning("Ponsel ganda pada data lama (%s): partner %s ditandai ub_duplikat_legacy", nomor, ids)

    @api.model
    def create_from_ui(self, partner):
        # Partner baru dari layar POS selalu pelanggan.
        if not partner.get("id"):
            self = self.with_context(ub_pelanggan=True)
        return super().create_from_ui(partner)

    def action_anonimkan(self):
        raise UserError(_("Anonimisasi harus melalui Permintaan Anonimisasi yang disetujui Manajer Operasional."))

    def _ub_anonimkan(self, permintaan):
        """Hanya dipanggil dari ub.permintaan.anonimisasi yang disetujui atau cron retensi (sudah diotorisasi)."""
        Tracking = self.env["mail.tracking.value"].sudo()
        for partner in self.sudo().filtered(lambda p: not p.ub_is_anonim):
            lama = {v for v in (partner.name, partner.display_name, partner.phone, partner.mobile, partner.email) if v}
            nama_baru = _("Pelanggan Anonim #%s", partner.id)
            vals = dict.fromkeys(FIELD_PII, False)
            vals.update({
                "name": nama_baru, "image_1920": False, "ub_persetujuan_promosi": False, "ub_is_anonim": True,
            })
            # Tracking ditulis saat commit dari nilai awal: buang yang tertunda agar nama/ponsel lama tidak tercatat (D17).
            partner._track_discard()
            partner.with_context(mail_notrack=True).write(vals)
            pesan = self.env["mail.message"].sudo().search([("model", "=", "res.partner"), ("res_id", "=", partner.id)])
            # Jejak lama (tracking nilai) dan salinan email/nama di pesan tidak boleh memunculkan identitas lagi.
            Tracking.search([("mail_message_id", "in", pesan.ids)]).unlink()
            pesan.filtered(lambda m: any(v in str(m.body or "") for v in lama)).write({"body": ""})
            # Many2one ke pelanggan ini di dokumen lain (mis. permintaan anonimisasi) menyimpan namanya sebagai teks.
            for nilai in Tracking.search([("field_id.relation", "=", "res.partner"), "|",
                                          ("old_value_integer", "=", partner.id), ("new_value_integer", "=", partner.id)]):
                nilai.write({kolom: nama_baru for kolom, id_kolom in (("old_value_char", "old_value_integer"),
                                                                      ("new_value_char", "new_value_integer"))
                             if nilai[id_kolom] == partner.id})
            self.env["mail.message"].sudo().search([("author_id", "=", partner.id)]).write({"email_from": False})
            self.env["ir.attachment"].sudo().search([("res_model", "=", "res.partner"),
                                                     ("res_id", "=", partner.id)]).unlink()
            partner.message_post(body=_("Data pribadi pelanggan dianonimkan (%s).", permintaan.name))

from datetime import time

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .akses import MANAJER, cek_peran

FIELD_UB = {"ub_aturan_sewa", "ub_khusus_member", "ub_jam_mulai", "ub_jam_selesai"}
PESAN_MANAJER = "Aturan sewa meja hanya dapat diubah Manajer Operasional."
# Konteks penanda: perubahan item lewat form pricelist sudah diaudit oleh write/create pricelist induknya.
KONTEKS_INDUK = "ub_audit_aturan_induk"


def _menit(jam):
    return round(jam * 60)


def _teks_jam(jam):
    return "%02d:%02d" % divmod(_menit(jam), 60)


class Pricelist(models.Model):
    """D-15 AturanHarga (UC-04, FR-13): pricelist sewa meja dengan jam berlaku (WIB) dan cakupan member.
    Nilai tarif = item pricelist; berlaku_sejak = date_start item."""

    _inherit = "product.pricelist"

    ub_aturan_sewa = fields.Boolean("Aturan Sewa Meja", tracking=True,
                                    help="Dipakai sesi meja untuk menghitung tarif sewa per segmen jam.")
    ub_khusus_member = fields.Boolean("Khusus Member Aktif", tracking=True)
    ub_jam_mulai = fields.Float("Jam Mulai (WIB)", tracking=True,
                                help="Jam mulai dan selesai 00:00–00:00 berarti tarif dasar sepanjang hari.")
    ub_jam_selesai = fields.Float("Jam Selesai (WIB)", tracking=True)

    def _ub_is_dasar(self):
        return not self.ub_jam_mulai and not self.ub_jam_selesai

    @api.model
    def _ub_aturan_aktif(self):
        return self.sudo().with_context(active_test=True).search([("ub_aturan_sewa", "=", True)])

    def _ub_pricelist_pada(self, menit, is_member):
        """self = aturan aktif. Urutan: aturan member (bila member) → jendela non-member → dasar non-member,
        sehingga tarif member tetap didahulukan atas Early Time (UC-11)."""
        def cocok(member):
            kelompok = self.filtered(lambda p: p.ub_khusus_member == member)
            return (kelompok.filtered(lambda p: not p._ub_is_dasar()
                                      and _menit(p.ub_jam_mulai) <= menit < _menit(p.ub_jam_selesai))
                    or kelompok.filtered(lambda p: p._ub_is_dasar()))
        return ((is_member and cocok(True)) or cocok(False))[:1]

    def _ub_batas_jam(self):
        menit = {0} | {_menit(j) for p in self for j in (p.ub_jam_mulai, p.ub_jam_selesai) if _menit(j) < 24 * 60}
        return tuple(time(*divmod(m, 60)) for m in sorted(menit))

    @api.constrains("ub_aturan_sewa", "ub_khusus_member", "ub_jam_mulai", "ub_jam_selesai", "active")
    def _check_ub_jendela(self):
        aturan = self._ub_aturan_aktif()
        for p in aturan:
            if not p._ub_is_dasar() and not 0 <= p.ub_jam_mulai < p.ub_jam_selesai <= 24:
                raise ValidationError(_("%s: jam mulai harus lebih awal daripada jam selesai (rentang 00:00–24:00).",
                                        p.name))
        for member in (False, True):
            kelompok = aturan.filtered(lambda p: p.ub_khusus_member == member)
            dasar = kelompok.filtered(lambda p: p._ub_is_dasar())
            if len(dasar) > 1:
                raise ValidationError(_("Hanya boleh ada satu tarif dasar (jam 00:00–00:00) per kelompok: %s.",
                                        ", ".join(dasar.mapped("name"))))
            if not member and aturan and not dasar:
                raise ValidationError(_("Aturan sewa non-member wajib punya satu tarif dasar (jam 00:00–00:00)."))
            jendela = (kelompok - dasar).sorted("ub_jam_mulai")
            for a, b in zip(jendela, jendela[1:]):
                if b.ub_jam_mulai < a.ub_jam_selesai:
                    raise ValidationError(_("Aturan %(a)s (%(ja)s) tumpang tindih dengan %(b)s (%(jb)s).",
                                            a=a.name, ja=a._ub_teks_jendela(), b=b.name, jb=b._ub_teks_jendela()))

    def _ub_teks_jendela(self):
        return _("sepanjang hari") if self._ub_is_dasar() else "%s–%s" % (
            _teks_jam(self.ub_jam_mulai), _teks_jam(self.ub_jam_selesai))

    def _ub_ringkasan(self):
        self.ensure_one()
        nilai = "; ".join(item._ub_ringkasan() for item in self.item_ids) or _("tanpa tarif")
        return " · ".join([self.name, self._ub_teks_jendela(), _("member") if self.ub_khusus_member else _("non-member"),
                           _("aktif") if self.active else _("nonaktif"), nilai])

    def _ub_potret(self):
        return {p.id: p._ub_ringkasan() for p in self.sudo().with_context(active_test=False) if p.ub_aturan_sewa}

    def _ub_audit(self, sebelum, sesudah):
        # Data modul dan migrasi (superuser) tidak dicatat; perubahan oleh akun dicatat dengan aktornya.
        if self.env.su:
            return
        for pid in set(sebelum) | set(sesudah):
            if sebelum.get(pid) != sesudah.get(pid):
                self.env["ub.audit.harga"].sudo().create({
                    "jenis": "aturan", "aktor_id": self.env.uid,
                    "pricelist_id": pid if pid in sesudah else False,
                    "sebelum": sebelum.get(pid) or "-", "sesudah": sesudah.get(pid) or "-",
                })

    def _ub_cek_manajer(self):
        cek_peran(self.env, MANAJER, pesan=_(PESAN_MANAJER))

    @api.model_create_multi
    def create(self, vals_list):
        if any(FIELD_UB & {k for k, v in vals.items() if v} for vals in vals_list):
            self._ub_cek_manajer()
        records = super(Pricelist, self.with_context(**{KONTEKS_INDUK: True})).create(vals_list).with_env(self.env)
        records._ub_audit({}, records._ub_potret())
        return records

    def write(self, vals):
        if FIELD_UB & set(vals) or any(p.sudo().ub_aturan_sewa for p in self):
            self._ub_cek_manajer()
        sebelum = self._ub_potret()
        res = super(Pricelist, self.with_context(**{KONTEKS_INDUK: True})).write(vals)
        self._ub_audit(sebelum, self._ub_potret())
        return res

    def unlink(self):
        sebelum = self._ub_potret()
        if sebelum:
            self._ub_cek_manajer()
        res = super().unlink()
        self._ub_audit(sebelum, {})
        return res


class PricelistItem(models.Model):
    _inherit = "product.pricelist.item"

    @api.constrains("fixed_price", "percent_price", "compute_price", "pricelist_id")
    def _check_ub_harga_sewa(self):
        for item in self.filtered(lambda i: i.pricelist_id.ub_aturan_sewa):
            if item.fixed_price < 0 or not 0 <= item.percent_price <= 100:
                raise ValidationError(_("Nilai aturan sewa %s tidak boleh negatif.", item.pricelist_id.name))

    def _ub_ringkasan(self):
        if self.compute_price == "fixed":
            teks = "Rp{:,.0f}".format(self.fixed_price).replace(",", ".")
        elif self.compute_price == "percentage":
            teks = _("diskon %s%%", "{:g}".format(self.percent_price))
        else:
            teks = _("formula")
        for label, tanggal in ((_("mulai"), self.date_start), (_("sampai"), self.date_end)):
            if tanggal:
                teks += " %s %s" % (label, fields.Datetime.context_timestamp(self, tanggal).strftime("%d/%m/%Y %H:%M"))
        return teks

    def _ub_aturan(self, vals_list=()):
        Pricelist = self.env["product.pricelist"]
        ids = set(self.pricelist_id.ids) | {v["pricelist_id"] for v in vals_list if v.get("pricelist_id")}
        return Pricelist.browse(ids).filtered(lambda p: p.sudo().ub_aturan_sewa)

    def _ub_ubah(self, aturan, fungsi):
        if aturan:
            aturan._ub_cek_manajer()
        audit = aturan and not self.env.context.get(KONTEKS_INDUK)
        sebelum = aturan._ub_potret() if audit else {}
        hasil = fungsi()
        if audit:
            aturan._ub_audit(sebelum, aturan._ub_potret())
        return hasil

    @api.model_create_multi
    def create(self, vals_list):
        return self._ub_ubah(self._ub_aturan(vals_list), lambda: super(PricelistItem, self).create(vals_list))

    def write(self, vals):
        return self._ub_ubah(self._ub_aturan([vals]), lambda: super(PricelistItem, self).write(vals))

    def unlink(self):
        return self._ub_ubah(self._ub_aturan(), lambda: super(PricelistItem, self).unlink())

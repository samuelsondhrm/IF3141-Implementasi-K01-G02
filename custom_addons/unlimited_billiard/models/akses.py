from odoo import _, api, fields, models
from odoo.exceptions import AccessError

# R-01 / FR-14: grup bisnis (security/ub_security.xml).
OWNER = "unlimited_billiard.group_ub_owner"
ADMIN = "unlimited_billiard.group_ub_admin"
KITCHEN = "unlimited_billiard.group_ub_kitchen"
MANAJER = "unlimited_billiard.group_ub_manajer"

# ACL Odoo bersifat aditif (base.group_user bahkan bisa membaca stock.quant dan menulis stock.move.line),
# jadi batas Owner ditegakkan di sini, bukan hanya lewat ir.model.access.
OWNER_TANPA_TULIS = ("pos.", "purchase.", "stock.", "ub.", "product.", "loyalty.", "account.", "mrp.",
                     "res.partner", "restaurant.", "uom.", "report.")
OWNER_TANPA_BACA = ("stock.", "mrp.", "report.stock.", "ub.stock.opname", "ub.serah.terima.shift",
                    "ub.detail.serah.terima", "ub.mutasi.stok", "ub.item.pesanan")


def cek_peran(env, *grup, pesan=None):
    """Tolak aksi bila pengguna bukan anggota salah satu grup (superuser/cron selalu lolos)."""
    if env.su or any(env.user.has_group(g) for g in grup):
        return
    raise AccessError(pesan or _("Anda tidak memiliki peran untuk melakukan aksi ini."))


class Base(models.AbstractModel):
    _inherit = "base"

    @api.model
    def check_access_rights(self, operation, raise_exception=True):
        allowed = super().check_access_rights(operation, raise_exception=raise_exception)
        if allowed and not self.env.su and self._ub_ditolak_untuk_owner(operation):
            if raise_exception:
                raise AccessError(_("Owner hanya dapat membaca laporan yang diizinkan (%(model)s: %(op)s).",
                                    model=self._name, op=operation))
            return False
        return allowed

    @api.model
    def _ub_ditolak_untuk_owner(self, operation):
        prefix = OWNER_TANPA_BACA if operation == "read" else OWNER_TANPA_TULIS
        return self._name.startswith(prefix) and self.env.user.has_group(OWNER)


class AuditAkses(models.Model):
    """FR-14 op. (7): riwayat perubahan peran/akun (aktor, waktu, sebelum-sesudah; tanpa kata sandi)."""

    _name = "ub.audit.akses"
    _description = "Audit Hak Akses"
    _order = "id desc"

    user_id = fields.Many2one("res.users", string="Akun", required=True, readonly=True, ondelete="cascade",
                              context={"active_test": False})
    aktor_id = fields.Many2one("res.users", string="Diubah Oleh", required=True, readonly=True)
    waktu = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True)
    jenis = fields.Selection([("buat", "Akun Dibuat"), ("ubah", "Peran/Status Diubah")], required=True, readonly=True)
    grup_sebelum = fields.Text(readonly=True)
    grup_sesudah = fields.Text(readonly=True)
    perubahan = fields.Text(readonly=True)
    aktif_sebelum = fields.Boolean(readonly=True)
    aktif_sesudah = fields.Boolean(readonly=True)


class ResGroups(models.Model):
    _inherit = "res.groups"

    def _ub_hanya_sistem(self):
        if not (self.env.su or self.env.user._is_system()):
            raise AccessError(_("Struktur grup hanya dapat diubah Administrator teknis. "
                                "Ubah peran pengguna melalui form Pengguna."))

    @api.model_create_multi
    def create(self, vals_list):
        self._ub_hanya_sistem()
        return super().create(vals_list)

    def write(self, vals):
        if {"implied_ids", "users"} & set(vals):
            self._ub_hanya_sistem()
        return super().write(vals)

    def unlink(self):
        self._ub_hanya_sistem()
        return super().unlink()

    @api.model
    def get_groups_by_application(self):
        # FR-14 (D4): grup UB tidak berantai implied, jadi Odoo menjadikannya kotak centang yang hanya tampil di
        # mode debug. Satu akun satu peran, maka tampilkan sebagai pilihan (urut Owner, Kitchen, Admin, Manajer).
        kategori = self.env.ref("unlimited_billiard.module_category_ub", raise_if_not_found=False)
        return [(app, "selection", gs.sorted(lambda g: (len(g.trans_implied_ids & gs), g.id)), nama)
                if app == kategori else (app, jenis, gs, nama)
                for app, jenis, gs, nama in super().get_groups_by_application()]


class ResUsers(models.Model):
    _inherit = "res.users"

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        users._ub_cek_eskalasi()
        users._ub_catat_audit("buat", {u.id: (self.env["res.groups"], False) for u in users})
        return users

    def write(self, vals):
        pantau = {"groups_id", "active"} & set(vals) or any(k.startswith(("in_group_", "sel_groups_")) for k in vals)
        if not pantau:
            return super().write(vals)
        self._ub_cek_target()
        sebelum = {u.id: (u.groups_id, u.active) for u in self.with_context(active_test=False)}
        res = super().write(vals)
        self._ub_cek_eskalasi()
        self._ub_catat_audit("ubah", sebelum)
        return res

    def _ub_aktor_teknis(self):
        return self.env.su or self.env.user._is_system()

    def _ub_cek_target(self):
        """Manajer mengelola akun bisnis, bukan akun Administrator teknis."""
        sistem = self.env.ref("base.group_system")
        if not self._ub_aktor_teknis() and any(sistem in u.groups_id for u in self):
            raise AccessError(_("Akun Administrator teknis hanya dapat diubah oleh Administrator teknis."))

    def _ub_cek_eskalasi(self):
        sistem = self.env.ref("base.group_system")
        if not self._ub_aktor_teknis() and any(sistem in u.groups_id for u in self):
            raise AccessError(_("Peran Administrator teknis (Settings) tidak dapat diberikan oleh Manajer."))

    def _ub_catat_audit(self, jenis, sebelum):
        Audit = self.env["ub.audit.akses"].sudo()
        for user in self.with_context(active_test=False):
            grup_lama, aktif_lama = sebelum.get(user.id, (self.env["res.groups"], False))
            tambah, hapus = user.groups_id - grup_lama, grup_lama - user.groups_id
            if jenis == "ubah" and not tambah and not hapus and aktif_lama == user.active:
                continue
            Audit.create({
                "user_id": user.id, "aktor_id": self.env.user.id, "jenis": jenis,
                "grup_sebelum": ", ".join(sorted(grup_lama.mapped("full_name"))),
                "grup_sesudah": ", ".join(sorted(user.groups_id.mapped("full_name"))),
                "perubahan": "\n".join(["+ %s" % g for g in sorted(tambah.mapped("full_name"))]
                                       + ["- %s" % g for g in sorted(hapus.mapped("full_name"))]),
                "aktif_sebelum": aktif_lama, "aktif_sesudah": user.active,
            })

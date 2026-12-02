from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError
from odoo.tools import float_is_zero

from .akses import MANAJER, cek_peran


STATUS_KAS = [("terbuka", "Terbuka"), ("ditutup", "Ditutup"), ("dikoreksi", "Dikoreksi")]


class PosSession(models.Model):
    """R-07 / FR-10, UC-05/12: kas awal wajib, selisih kas wajib berketerangan, angka penutupan dibekukan."""

    _inherit = "pos.session"

    ub_kas_seharusnya = fields.Monetary(string="Kas Seharusnya (saat tutup)", readonly=True, copy=False)
    ub_selisih_kas = fields.Monetary(string="Selisih Kas (saat tutup)", readonly=True, copy=False)
    ub_koreksi_ids = fields.One2many("ub.koreksi.kas", "session_id", string="Koreksi Kas", readonly=True)
    # STD 1.1.c SesiKas: status turunan; state bawaan Odoo tetap 'closed' agar alur POS/akuntansi tidak berubah.
    ub_status_kas = fields.Selection(STATUS_KAS, string="Status Kas", compute="_compute_ub_status_kas", store=True)
    # Kas awal (dan kas masuk/keluar) tercatat sebagai baris kas yang disembunyikan dari Admin oleh aturan rekam
    # account.move (Purchase User / Invoice POS User). Tanpa sudo kas seharusnya kehilangan kas awal sehingga
    # selisih dan jurnal selisih kas ikut salah.
    cash_register_total_entry_encoding = fields.Monetary(compute_sudo=True)
    cash_register_balance_end = fields.Monetary(compute_sudo=True)
    cash_register_difference = fields.Monetary(compute_sudo=True)

    @api.depends("state", "ub_koreksi_ids")
    def _compute_ub_status_kas(self):
        for sesi in self:
            if sesi.state != "closed":
                sesi.ub_status_kas = "terbuka"
            else:
                sesi.ub_status_kas = "dikoreksi" if sesi.ub_koreksi_ids else "ditutup"

    def _loader_params_res_partner(self):
        res = super()._loader_params_res_partner()
        res["search_params"]["fields"] += ["ub_persetujuan_data", "ub_persetujuan_promosi", "ub_status_member"]
        return res

    def _ub_pesan_selisih_tanpa_keterangan(self):
        self.ensure_one()
        # Compute bawaan tidak bergantung pada kas dihitung (balance_end_real); hitung ulang agar tidak basi.
        self.invalidate_recordset(["cash_register_balance_end", "cash_register_difference"])
        selisih = self.cash_register_difference
        if not self.config_id.cash_control or float_is_zero(selisih, precision_rounding=self.currency_id.rounding) \
                or (self.closing_notes or "").strip():
            return False
        return _("Kas dihitung berbeda %(selisih)s dari kas seharusnya %(seharusnya)s. Isi keterangan selisih "
                 "sebelum menutup sesi %(sesi)s.", selisih=_rupiah(selisih),
                 seharusnya=_rupiah(self.cash_register_balance_end), sesi=self.name)

    def close_session_from_ui(self, bank_payment_method_diff_pairs=None):
        # Ditolak lewat respons (bukan exception) agar popup tutup kasir tetap terbuka dan pesannya terbaca.
        pesan = self.state != "closed" and self._ub_pesan_selisih_tanpa_keterangan()
        if pesan:
            return {"successful": False, "title": _("Keterangan selisih kas wajib"), "message": pesan,
                    "redirect": False}
        return super().close_session_from_ui(bank_payment_method_diff_pairs)

    def _validate_session(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        for sesi in self.filtered(lambda s: s.config_id.cash_control):
            pesan = sesi._ub_pesan_selisih_tanpa_keterangan()
            if pesan:
                raise UserError(pesan)
            sesi.write({"ub_kas_seharusnya": sesi.cash_register_balance_end,
                        "ub_selisih_kas": sesi.cash_register_difference})
        return super()._validate_session(balancing_account, amount_to_balance, bank_payment_method_diffs)


def _rupiah(nilai):
    return "Rp {:,.0f}".format(nilai).replace(",", ".")


class KoreksiKas(models.Model):
    """Koreksi Manajer atas sesi kas yang sudah ditutup: catatan kompensasi beralasan (sebelum/sesudah),
    transaksi dan jurnal sesi yang terkunci tidak diubah."""

    _name = "ub.koreksi.kas"
    _description = "Koreksi Sesi Kas"
    _inherit = ["mail.thread"]
    _order = "id desc"

    session_id = fields.Many2one("pos.session", string="Sesi Kas", required=True, ondelete="restrict",
                                 domain=[("state", "=", "closed")])
    currency_id = fields.Many2one(related="session_id.currency_id")
    nilai_sebelum = fields.Monetary(string="Kas Dihitung Sebelum", readonly=True)
    nilai_sesudah = fields.Monetary(string="Kas Dihitung Sesudah", required=True)
    selisih_koreksi = fields.Monetary(compute="_compute_selisih_koreksi", store=True)
    alasan = fields.Text(required=True)
    dibuat_oleh = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    waktu = fields.Datetime(default=fields.Datetime.now, readonly=True)

    @api.depends("nilai_sebelum", "nilai_sesudah")
    def _compute_selisih_koreksi(self):
        for rec in self:
            rec.selisih_koreksi = rec.nilai_sesudah - rec.nilai_sebelum

    @api.model_create_multi
    def create(self, vals_list):
        cek_peran(self.env, MANAJER, pesan=_("Koreksi sesi kas hanya oleh Manajer Operasional."))
        for vals in vals_list:
            sesi = self.env["pos.session"].browse(vals.get("session_id"))
            if sesi.state != "closed":
                raise UserError(_("Koreksi hanya untuk sesi kas yang sudah ditutup."))
            if not (vals.get("alasan") or "").strip():
                raise UserError(_("Alasan koreksi wajib diisi."))
            vals["nilai_sebelum"] = sesi.cash_register_balance_end_real + sum(sesi.ub_koreksi_ids.mapped("selisih_koreksi"))
            vals["dibuat_oleh"] = self.env.uid
            vals.pop("waktu", None)
        records = super().create(vals_list)
        for rec in records:
            rec.session_id.sudo().message_post(body=_(
                "Sesi dikoreksi oleh %(manajer)s: kas dihitung %(sebelum)s → %(sesudah)s. Alasan: %(alasan)s",
                manajer=rec.dibuat_oleh.name, sebelum=_rupiah(rec.nilai_sebelum), sesudah=_rupiah(rec.nilai_sesudah),
                alasan=rec.alasan))
        return records

    def write(self, vals):
        if not self.env.su and set(vals) - {"message_main_attachment_id"}:
            raise UserError(_("Koreksi kas tidak dapat diubah; buat koreksi baru bila perlu."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_("Koreksi kas adalah jejak audit dan tidak dapat dihapus."))
        return super().unlink()


class LaporanKas(models.Model):
    """Rekap kas per shift (FR-10/FR-11): tunai/EDC/QRIS/gabungan, kas seharusnya vs dihitung, selisih, koreksi."""

    _name = "ub.laporan.kas"
    _description = "Rekap Kas per Shift"
    _auto = False
    _order = "start_at desc"
    _depends = {
        "pos.config": ["name"],
        "pos.session": ["name", "config_id", "user_id", "start_at", "stop_at", "state", "cash_register_balance_start",
                        "cash_register_balance_end_real", "ub_kas_seharusnya", "ub_selisih_kas", "closing_notes"],
        "pos.payment": ["session_id", "amount", "payment_method_id"],
        "ub.koreksi.kas": ["session_id", "selisih_koreksi"],
    }

    # Nama sesi/kasir sebagai teks: Owner membaca rekap tanpa akses ke model pos.session/pos.config.
    session_id = fields.Many2one("pos.session", string="Sesi Kas", readonly=True, groups="unlimited_billiard.group_ub_admin")
    sesi = fields.Char(string="Sesi Kas", readonly=True)
    kasir = fields.Char(readonly=True)
    user_id = fields.Many2one("res.users", string="Dibuka Oleh", readonly=True)
    start_at = fields.Datetime(string="Mulai", readonly=True)
    stop_at = fields.Datetime(string="Selesai", readonly=True)
    state = fields.Selection([("opening_control", "Pembukaan"), ("opened", "Berjalan"),
                              ("closing_control", "Penutupan"), ("closed", "Ditutup")], readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    kas_awal = fields.Monetary(readonly=True)
    tunai = fields.Monetary(string="Tunai", readonly=True)
    edc = fields.Monetary(string="EDC", readonly=True)
    qris = fields.Monetary(string="QRIS", readonly=True)
    lainnya = fields.Monetary(string="Metode Lain", readonly=True)
    total = fields.Monetary(string="Total Gabungan", readonly=True)
    kas_seharusnya = fields.Monetary(readonly=True)
    kas_dihitung = fields.Monetary(readonly=True)
    selisih_kas = fields.Monetary(readonly=True)
    koreksi = fields.Monetary(string="Koreksi Manajer", readonly=True)
    selisih_akhir = fields.Monetary(string="Selisih Setelah Koreksi", readonly=True)
    keterangan = fields.Text(string="Keterangan Selisih", readonly=True)
    status_kas = fields.Selection(STATUS_KAS, string="Status Kas", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW ub_laporan_kas AS (
                SELECT s.id, s.id AS session_id, s.name AS sesi, pc.name AS kasir, s.user_id, s.start_at, s.stop_at,
                       s.state,
                       c.currency_id,
                       s.cash_register_balance_start AS kas_awal,
                       COALESCE(p.tunai, 0) AS tunai, COALESCE(p.edc, 0) AS edc, COALESCE(p.qris, 0) AS qris,
                       COALESCE(p.lainnya, 0) AS lainnya, COALESCE(p.total, 0) AS total,
                       s.ub_kas_seharusnya AS kas_seharusnya,
                       s.cash_register_balance_end_real AS kas_dihitung,
                       s.ub_selisih_kas AS selisih_kas,
                       COALESCE(k.koreksi, 0) AS koreksi,
                       COALESCE(s.ub_selisih_kas, 0) + COALESCE(k.koreksi, 0) AS selisih_akhir,
                       s.closing_notes AS keterangan,
                       -- Status dari keberadaan koreksi, bukan nilainya: koreksi bernilai 0 tetap Dikoreksi.
                       CASE WHEN s.state = 'closed' AND COALESCE(k.jumlah_koreksi, 0) > 0 THEN 'dikoreksi'
                            WHEN s.state = 'closed' THEN 'ditutup' ELSE 'terbuka' END AS status_kas
                  FROM pos_session s
                  JOIN pos_config pc ON pc.id = s.config_id
                  JOIN res_company c ON c.id = pc.company_id
             LEFT JOIN (SELECT pp.session_id,
                               SUM(pp.amount) FILTER (WHERE imd.name = 'pm_tunai') AS tunai,
                               SUM(pp.amount) FILTER (WHERE imd.name = 'pm_edc') AS edc,
                               SUM(pp.amount) FILTER (WHERE imd.name = 'pm_qris') AS qris,
                               SUM(pp.amount) FILTER (WHERE imd.name IS NULL) AS lainnya,
                               SUM(pp.amount) AS total
                          FROM pos_payment pp
                     LEFT JOIN ir_model_data imd ON imd.model = 'pos.payment.method' AND imd.module = 'unlimited_billiard'
                                                AND imd.res_id = pp.payment_method_id
                                                AND imd.name IN ('pm_tunai', 'pm_edc', 'pm_qris')
                      GROUP BY pp.session_id) p ON p.session_id = s.id
             LEFT JOIN (SELECT session_id, SUM(selisih_koreksi) AS koreksi, COUNT(*) AS jumlah_koreksi
                          FROM ub_koreksi_kas GROUP BY session_id) k
                    ON k.session_id = s.id
            )
        """)

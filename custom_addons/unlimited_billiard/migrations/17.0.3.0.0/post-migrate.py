"""Upgrade 17.0.2.x → 17.0.3.0.0 (Handoff 04, G1–G6).

- G2: data/pos_data.xml bersifat noupdate, jadi jam berlaku Aturan Sewa Meja untuk empat pricelist bawaan diisi di
  sini, hanya bila ub_aturan_sewa masih kosong (konfigurasi Manajer tidak ditimpa). Reguler diisi lebih dulu agar
  constraint "satu tarif dasar non-member" terpenuhi. Nilainya sama dengan konstanta lama (10.30/14.30/19.00),
  sehingga tagihan tidak berubah.
- G1: baris stock opname yang sudah ada dibuat sebelum aturan "setiap bahan wajib Dihitung", jadi ditandai Dihitung
  (termasuk draf lama).
- G4/G5: ub_status_kas dan is_tanpa_konfirmasi adalah stored compute baru; Odoo menghitungnya saat kolom dibuat.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# (xmlid, khusus member, jam mulai, jam selesai) — 0–0 = tarif dasar sepanjang hari.
ATURAN_SEWA = [
    ("pricelist_reguler", False, 0, 0),
    ("pricelist_early_time", False, 10.5, 14.5),
    ("pricelist_member", True, 0, 19),
    ("pricelist_member_malam", True, 19, 24),
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    diisi = 0
    for xmlid, member, mulai, selesai in ATURAN_SEWA:
        pricelist = env.ref("unlimited_billiard.%s" % xmlid, raise_if_not_found=False)
        if pricelist and not pricelist.ub_aturan_sewa:
            pricelist.write({"ub_aturan_sewa": True, "ub_khusus_member": member,
                             "ub_jam_mulai": mulai, "ub_jam_selesai": selesai})
            diisi += 1
    cr.execute("UPDATE ub_stock_opname_line SET sudah_dihitung = TRUE WHERE sudah_dihitung IS NOT TRUE")
    _logger.info("17.0.3.0.0: aturan sewa diisi %s pricelist, %s baris opname ditandai dihitung.", diisi, cr.rowcount)

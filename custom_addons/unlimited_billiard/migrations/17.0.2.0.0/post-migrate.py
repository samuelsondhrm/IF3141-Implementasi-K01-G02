"""Upgrade 17.0.1.x → 17.0.2.0.0 (Handoff 02).

data/users_partners.xml bersifat noupdate, jadi -u tidak memperbarui grup akun demo lama. Migrasi ini
menetapkan satu grup bisnis per akun (R-01) dan mencabut grup berlebih (mis. Owner = Inventory/Purchase
Manager). Kata sandi, transaksi, dan stok tidak disentuh.

Kebijakan R-02 untuk transaksi lama: pesanan lunas/selesai tidak dipotong ulang (create_from_ui tidak memproses
ulang pesanan non-draf dan picking lamanya tetap). Pesanan draf yang sudah ada belum punya picking (versi lama
memotong saat lunas); bahannya dipotong saat pesanan itu disimpan/dibayar berikutnya. Jumlahnya dicatat di log
supaya bisa diperiksa sebelum operasional dilanjutkan.
"""
import logging

from odoo import SUPERUSER_ID, Command, api

_logger = logging.getLogger(__name__)

PERAN = {
    "user_rina": "group_ub_admin",
    "user_dimas": "group_ub_admin",
    "user_ujang": "group_ub_kitchen",
    "user_fajar": "group_ub_kitchen",
    "user_bayu": "group_ub_manajer",
    "user_hendra": "group_ub_owner",
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    for xmlid, grup in PERAN.items():
        user = env.ref("unlimited_billiard.%s" % xmlid, raise_if_not_found=False)
        if not user:
            continue
        sebelum = user.groups_id.mapped("full_name")
        user.write({"groups_id": [Command.set([env.ref("unlimited_billiard.%s" % grup).id])]})
        _logger.info("R-01 migrasi peran %s: %s → %s", user.login, sebelum, user.groups_id.mapped("full_name"))

    draf = env["pos.order"].search([("state", "=", "draft")])
    if draf:
        _logger.warning("R-02: %s pesanan POS draf dari versi lama (%s) belum memotong bahan; bahan dipotong "
                        "saat pesanan disimpan/dibayar berikutnya. Periksa sebelum operasional.",
                        len(draf), ", ".join(draf.mapped("pos_reference")[:20]))

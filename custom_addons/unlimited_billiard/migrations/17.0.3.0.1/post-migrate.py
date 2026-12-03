"""Upgrade → 17.0.3.0.1: data/company.xml bersifat noupdate, jadi logo Unlimited Billiard & Cafe dipasang ke
perusahaan utama di sini (menggantikan placeholder "Your Logo" bawaan Odoo di struk, laporan, dan login)."""
import base64

from odoo import SUPERUSER_ID, api
from odoo.tools.misc import file_open


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    with file_open("unlimited_billiard/static/img/logo.png", "rb") as logo:
        env.ref("base.main_company").logo = base64.b64encode(logo.read())

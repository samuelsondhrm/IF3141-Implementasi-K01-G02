import logging

from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from ..models.akses import ADMIN
from ..models.tiket_kitchen import validasi_jpeg

_logger = logging.getLogger(__name__)


class KitchenTicketProxy(http.Controller):
    # shortcut: meniru endpoint IoT Box supaya tiket Kitchen (L-10) tersimpan sebagai gambar,
    # bukan dicetak; ganti dengan printer ePOS/IoT sungguhan bila perangkatnya ada.
    @http.route("/hw_proxy/default_printer_action", type="json", auth="user")
    def default_printer_action(self, data=None, **kw):
        """Balas True hanya jika gambar tiket tersimpan pada ub.tiket.kitchen yang sah (R-03)."""
        if not isinstance(data, dict):
            return False
        if data.get("action") == "cashbox":
            return True  # tidak ada laci kas fisik
        if data.get("action") != "print_receipt" or not request.env.user.has_group(ADMIN):
            return False
        gambar = validasi_jpeg(data.get("receipt"))
        try:
            tiket = request.env["ub.tiket.kitchen"].browse(int(data.get("ub_tiket_id") or 0)).exists()
        except (TypeError, ValueError):
            return False
        if not gambar or not tiket or tiket.status_kirim == "terkirim":
            if tiket and tiket.status_kirim != "terkirim":
                tiket.status_kirim = "gagal"
            return False
        try:
            tiket._simpan_gambar(gambar)  # hak tulis pengguna sendiri, tanpa sudo
        except (AccessError, UserError):
            _logger.warning("Tiket Kitchen %s gagal disimpan", tiket.id, exc_info=True)
            return False
        return True

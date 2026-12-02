from odoo import _, http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.web.controllers.action import Action


class UbAction(Action):
    @http.route()
    def load(self, action_id, additional_context=None):
        aksi = super().load(action_id, additional_context=additional_context)
        # FR-14 (D5): bawaan Odoo hanya memakai groups_id aksi untuk menyaring menu; aksi yang dibuka
        # langsung lewat URL (mis. /web#action=base.action_res_users) juga harus ditolak.
        grup = request.env["res.groups"].browse((aksi or {}).get("groups_id") or [])
        if grup and not (grup & request.env.user.groups_id):
            raise AccessError(_("Anda tidak memiliki akses ke menu ini."))
        return aksi

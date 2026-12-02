/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { Order } from "@point_of_sale/app/store/models";

// FR-12: pratinjau "Poin Won" di layar dan setruk mengikuti server (PosOrder._ub_poin_order):
// poin dibulatkan ke bawah (mis. 0,8 → 0), bukan pecahan bawaan pos_loyalty.
patch(Order.prototype, {
    getLoyaltyPoints() {
        return super.getLoyaltyPoints(...arguments).map((stat) => {
            const won = Math.trunc(stat.points.won);
            return {
                ...stat,
                points: {
                    ...stat.points,
                    won,
                    total: parseFloat((stat.points.total - (stat.points.won - won)).toFixed(2)),
                },
            };
        });
    },
});

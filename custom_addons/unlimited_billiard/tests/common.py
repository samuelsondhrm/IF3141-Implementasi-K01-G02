from uuid import uuid4

from odoo import fields


def buka_sesi_kas(env, kas_awal=0):
    """Buka sesi kas seperti layar POS: open_ui lalu isi kas awal (FR-10: kas awal wajib sebelum transaksi)."""
    config = env.ref("unlimited_billiard.pos_config_kasir_admin")
    if not config.current_session_id:
        config.open_ui()
    session = config.current_session_id
    if session.state == "opening_control":
        session.set_cashbox_pos(kas_awal, False)
    return session


def data_pesanan(env, baris, partner=None, uid=None, bayar=True, metode=None, sesi=None):
    """Meniru JSON pesanan dari layar POS (export_as_JSON) untuk create_from_ui.

    baris = [(product, qty), (product, qty, {'uuid': ..., 'price_unit': ..., kolom lain}), ...]
    bayar = True (lunas tunai) / False (draf) / list [(payment_method, jumlah), ...].
    """
    session = sesi or buka_sesi_kas(env)
    pricelist = session.config_id.pricelist_id
    order_lines = []
    for item in baris:
        product, qty = item[0], item[1]
        opsi = dict(item[2]) if len(item) > 2 else {}
        price = opsi.pop("price_unit", None)
        if price is None:
            price = pricelist._get_product_price(product, qty or 1.0)
        vals = {
            "product_id": product.id, "qty": qty, "price_unit": price,
            "price_subtotal": price * qty, "price_subtotal_incl": price * qty,
            "discount": 0, "tax_ids": [(6, 0, [])], "pack_lot_ids": [], "uuid": opsi.pop("uuid", None) or str(uuid4()),
        }
        vals.update(opsi)
        order_lines.append((0, 0, vals))
    total = sum(line[2]["price_subtotal_incl"] for line in order_lines)
    if bayar is True:
        bayar = [(metode or env.ref("unlimited_billiard.pm_tunai"), total)]
    payments = [(0, 0, {
        "amount": jumlah, "name": fields.Datetime.to_string(fields.Datetime.now()), "payment_method_id": pm.id,
    }) for pm, jumlah in (bayar or [])]
    uid = uid or str(uuid4())[:14]
    return {
        "amount_paid": sum(j for _pm, j in (bayar or [])), "amount_return": 0, "amount_tax": 0,
        "amount_total": total, "date_order": fields.Datetime.to_string(fields.Datetime.now()),
        "fiscal_position_id": False, "pricelist_id": pricelist.id, "lines": order_lines,
        "name": "Order %s" % uid, "partner_id": partner and partner.id, "pos_session_id": session.id,
        "sequence_number": 1, "statement_ids": payments, "uid": uid, "user_id": env.user.id,
        "to_invoice": False,
    }


def kirim_pesanan(env, data, draft):
    res = env["pos.order"].create_from_ui([{"data": data, "id": data["uid"], "to_invoice": False}], draft=draft)
    return env["pos.order"].browse(res[0]["id"]) if res else env["pos.order"]


def buat_pesanan_pos(env, lines, partner=None, draft=False, uid=None):
    """lines = [(product, qty), ...]; draft=True menyimpan pesanan tanpa pembayaran."""
    return kirim_pesanan(env, data_pesanan(env, lines, partner=partner, uid=uid, bayar=not draft), draft)


def stok(product):
    product.invalidate_recordset(["qty_available"])
    return product.with_context(location=product.env.ref("stock.stock_location_stock").id).qty_available

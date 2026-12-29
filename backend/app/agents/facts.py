"""Turn the rows of the diagnostic SQL checks into structured facts, charts and scenarios.

Everything here is pure computation over query results: no new numbers are invented,
so the verifier can whitelist every value in the serialized facts.
"""
from __future__ import annotations

from typing import Any

from app.agents.timeparse import Period
from app.services.formatting import pct_change, round2, to_float


def _pct(cur: float, prev: float) -> float | None:
    if prev in (0, None):
        return None
    return pct_change(cur, prev)


def _pair(rows: list[dict[str, Any]], key: str) -> dict[Any, dict[str, dict[str, Any]]]:
    out: dict[Any, dict[str, dict[str, Any]]] = {}
    for r in rows or []:
        k = r.get(key)
        p = r.get("period")
        if k is None or p not in ("current", "previous"):
            continue
        out.setdefault(k, {})[p] = r
    return out


def _chg(cur: float, prev: float) -> tuple[float, float | None]:
    return round2(cur - prev), _pct(cur, prev)


# --------------------------------------------------------------------------- facts
def build_facts(results: dict[str, list[dict[str, Any]]], cur: Period, prev: Period, yoy: Period) -> dict[str, Any]:
    F: dict[str, Any] = {
        "period": {"label": cur.label, "start": cur.start.isoformat(), "end": cur.end_incl.isoformat()},
        "previous": {"label": prev.label, "start": prev.start.isoformat(), "end": prev.end_incl.isoformat()},
        "yoy": {"label": yoy.label, "start": yoy.start.isoformat(), "end": yoy.end_incl.isoformat()},
    }
    _headline(F, results)
    _categories(F, results)
    _products(F, results)
    _regions_segments(F, results)
    _devices(F, results)
    _cancellations(F, results)
    _refunds(F, results)
    _payments(F, results)
    _tickets(F, results)
    F["monthly"] = [
        {"label": r["label"], "month": r["month"], "net_revenue": to_float(r["net_revenue"]),
         "gross_revenue": to_float(r["gross_revenue"]), "refunds": to_float(r["refunds"]),
         "gross_profit": to_float(r["gross_profit"]), "orders": int(r["completed_orders"])}
        for r in results.get("monthly_trend", [])
    ]
    F["scenarios"] = detect_scenarios(F)
    return F


def _headline(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    rows = {r["period"]: r for r in results.get("headline", [])}
    c, p = rows.get("current"), rows.get("previous")
    if not c or not p:
        return
    net_cur, net_prev = to_float(c["net_revenue"]), to_float(p["net_revenue"])
    gross_cur, gross_prev = to_float(c["gross_revenue"]), to_float(p["gross_revenue"])
    ref_cur, ref_prev = to_float(c["refunds"]), to_float(p["refunds"])
    orders_cur, orders_prev = int(c["completed_orders"]), int(p["completed_orders"])
    aov_cur, aov_prev = to_float(c["aov"]), to_float(p["aov"])
    gp_cur, gp_prev = to_float(c["gross_profit"]), to_float(p["gross_profit"])
    cogs_cur, cogs_prev = to_float(c["cogs"]), to_float(p["cogs"])
    volume_effect = round2((orders_cur - orders_prev) * aov_prev)
    aov_effect = round2(orders_cur * (aov_cur - aov_prev))
    yoy_row = next((r for r in results.get("headline_yoy", []) if r.get("period") == "previous"), None)
    yoy_net = to_float(yoy_row["net_revenue"]) if yoy_row else 0.0
    h = {
        "net_cur": round2(net_cur), "net_prev": round2(net_prev), "net_change": round2(net_cur - net_prev), "net_pct": _pct(net_cur, net_prev),
        "gross_cur": round2(gross_cur), "gross_prev": round2(gross_prev), "gross_change": round2(gross_cur - gross_prev), "gross_pct": _pct(gross_cur, gross_prev),
        "ref_cur": round2(ref_cur), "ref_prev": round2(ref_prev), "ref_change": round2(ref_cur - ref_prev),
        "ref_ratio": round(ref_cur / ref_prev, 2) if ref_prev else None, "ref_pct": _pct(ref_cur, ref_prev),
        "orders_cur": orders_cur, "orders_prev": orders_prev, "orders_change": orders_cur - orders_prev, "orders_pct": _pct(orders_cur, orders_prev),
        "aov_cur": round2(aov_cur), "aov_prev": round2(aov_prev), "aov_change": round2(aov_cur - aov_prev), "aov_pct": _pct(aov_cur, aov_prev),
        "gp_cur": round2(gp_cur), "gp_prev": round2(gp_prev), "gp_change": round2(gp_cur - gp_prev), "gp_pct": _pct(gp_cur, gp_prev),
        "margin_cur": round(gp_cur / gross_cur * 100, 2) if gross_cur else 0.0,
        "margin_prev": round(gp_prev / gross_prev * 100, 2) if gross_prev else 0.0,
        "cogs_cur": round2(cogs_cur), "cogs_prev": round2(cogs_prev), "cogs_change": round2(cogs_cur - cogs_prev), "cogs_pct": _pct(cogs_cur, cogs_prev),
        "volume_effect": volume_effect, "volume_effect_abs": abs(volume_effect),
        "aov_effect": aov_effect, "aov_effect_abs": abs(aov_effect),
        "refund_effect": round2(-(ref_cur - ref_prev)),
        "yoy_net": round2(yoy_net), "yoy_pct": _pct(net_cur, yoy_net) if yoy_net else None,
        "refund_rate_cur": round(ref_cur / gross_cur * 100, 2) if gross_cur else 0.0,
        "refund_rate_prev": round(ref_prev / gross_prev * 100, 2) if gross_prev else 0.0,
        "orders_cur_at_prev_aov": round2(orders_cur * aov_prev),
    }
    h["margin_pp"] = round(h["margin_cur"] - h["margin_prev"], 2)
    h["ref_share_of_decline"] = round((ref_cur - ref_prev) / abs(net_cur - net_prev) * 100, 1) if net_cur != net_prev else None
    h["aov_effect_share"] = round(abs(aov_effect) / abs(gross_cur - gross_prev) * 100, 1) if gross_cur != gross_prev else None
    F["headline"] = h


def _categories(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    pairs = _pair(results.get("category", []), "category")
    total_change = F.get("headline", {}).get("net_change")
    out = []
    for name, d in pairs.items():
        c, p = d.get("current"), d.get("previous")
        cn, pn = to_float(c["net_revenue"]) if c else 0.0, to_float(p["net_revenue"]) if p else 0.0
        change, pct = _chg(cn, pn)
        out.append({
            "name": name, "cur_net": round2(cn), "prev_net": round2(pn), "change": change, "pct": pct,
            "share_of_change": round(change / total_change * 100, 1) if total_change not in (None, 0) else None,
            "cur_gross": round2(c["gross_revenue"]) if c else 0.0, "prev_gross": round2(p["gross_revenue"]) if p else 0.0,
            "cur_refunds": round2(c["refunds"]) if c else 0.0, "prev_refunds": round2(p["refunds"]) if p else 0.0,
            "cur_gp": round2(c["gross_profit"]) if c else 0.0, "prev_gp": round2(p["gross_profit"]) if p else 0.0,
            "cur_units": int(c["units"]) if c else 0, "prev_units": int(p["units"]) if p else 0,
            "cur_orders": int(c["line_orders"]) if c else 0, "prev_orders": int(p["line_orders"]) if p else 0,
        })
    out.sort(key=lambda x: x["change"])
    F["categories"] = out
    if out:
        others = [c for c in out if c["name"] != "Laptops"]
        if others:
            prev_sum = sum(c["prev_net"] for c in others)
            cur_sum = sum(c["cur_net"] for c in others)
            F["categories_ex_laptops"] = {
                "prev": round2(prev_sum), "cur": round2(cur_sum), "change": round2(cur_sum - prev_sum), "pct": _pct(cur_sum, prev_sum),
            }
    if "Laptops" in pairs and F.get("headline"):
        lap = next((c for c in out if c["name"] == "Laptops"), None)
        if lap:
            F["laptops"] = {
                **lap,
                "gross_change": round2(lap["cur_gross"] - lap["prev_gross"]),
                "gross_pct": _pct(lap["cur_gross"], lap["prev_gross"]),
                "gp_change": round2(lap["cur_gp"] - lap["prev_gp"]),
                "gp_share": round((lap["cur_gp"] - lap["prev_gp"]) / F["headline"]["gp_change"] * 100, 1) if F["headline"]["gp_change"] else None,
            }


def _products(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    pairs = _pair(results.get("products", []), "product")
    items = []
    for name, d in pairs.items():
        c, p = d.get("current"), d.get("previous")
        cn, pn = to_float(c["net_revenue"]) if c else 0.0, to_float(p["net_revenue"]) if p else 0.0
        change, pct = _chg(cn, pn)
        items.append({
            "name": name, "category": (c or p or {}).get("category"),
            "cur": round2(cn), "prev": round2(pn), "change": change, "pct": pct,
            "cur_units": int(c["units"]) if c else 0, "prev_units": int(p["units"]) if p else 0,
        })
    decliners = sorted([i for i in items if i["change"] < 0], key=lambda x: x["change"])
    gainers = sorted([i for i in items if i["change"] > 0], key=lambda x: -x["change"])
    top_cur = sorted(items, key=lambda x: -x["cur"])
    top5 = decliners[:5]
    F["products"] = {
        "decliners": decliners[:10], "gainers": gainers[:5],
        "top_current": top_cur[:5],
        "top5_change_sum": round2(sum(d["change"] for d in top5)),
        "top5_share_of_decline": round(sum(d["change"] for d in top5) / F["headline"]["net_change"] * 100, 1) if F.get("headline") and F["headline"]["net_change"] else None,
        "top5_all_laptops": bool(top5) and all(d["category"] == "Laptops" for d in top5),
    }


def _regions_segments(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    for key, check in (("regions", "region"), ("segments", "segment")):
        pairs = _pair(results.get(check, []), check)
        items = []
        for name, d in pairs.items():
            c, p = d.get("current"), d.get("previous")
            cn, pn = to_float(c["net_revenue"]) if c else 0.0, to_float(p["net_revenue"]) if p else 0.0
            change, pct = _chg(cn, pn)
            items.append({"name": name, "cur": round2(cn), "prev": round2(pn), "change": change, "pct": pct})
        items.sort(key=lambda x: -x["cur"])
        F[key] = {
            "rows": items, "count": len(items),
            "declined_count": sum(1 for i in items if i["change"] < 0),
        }


def _devices(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    rows = results.get("conversion_by_device", [])
    pairs = _pair(rows, "device")
    fields = ["sessions", "product_view_sessions", "add_to_cart_sessions", "checkout_sessions", "purchase_sessions"]
    devices: dict[str, dict[str, Any]] = {}
    totals = {p: {f: 0 for f in fields} for p in ("current", "previous")}
    for dev, d in pairs.items():
        c, p = d.get("current"), d.get("previous")
        if not c or not p:
            continue
        cvals = {f: int(c[f]) for f in fields}
        pvals = {f: int(p[f]) for f in fields}
        entry = {
            "device": dev,
            "cur": {**cvals, "conversion_rate": to_float(c["conversion_rate"]), "checkout_start_rate": to_float(c["checkout_start_rate"]), "checkout_completion_rate": to_float(c["checkout_completion_rate"])},
            "prev": {**pvals, "conversion_rate": to_float(p["conversion_rate"]), "checkout_start_rate": to_float(p["checkout_start_rate"]), "checkout_completion_rate": to_float(p["checkout_completion_rate"])},
        }
        entry["conv_pp"] = round(entry["cur"]["conversion_rate"] - entry["prev"]["conversion_rate"], 2)
        entry["conv_pct"] = _pct(entry["cur"]["conversion_rate"], entry["prev"]["conversion_rate"])
        entry["sessions_pct"] = _pct(entry["cur"]["sessions"], entry["prev"]["sessions"])
        entry["purchase_change"] = entry["cur"]["purchase_sessions"] - entry["prev"]["purchase_sessions"]
        entry["checkout_completion_pp"] = round(entry["cur"]["checkout_completion_rate"] - entry["prev"]["checkout_completion_rate"], 2)
        entry["checkout_completion_pct"] = _pct(entry["cur"]["checkout_completion_rate"], entry["prev"]["checkout_completion_rate"])
        entry["checkout_start_pp"] = round(entry["cur"]["checkout_start_rate"] - entry["prev"]["checkout_start_rate"], 2)
        devices[dev] = entry
        for period, vals in (("current", cvals), ("previous", pvals)):
            for f in fields:
                totals[period][f] += vals[f]

    def overall(t: dict[str, int]) -> dict[str, Any]:
        return {
            **t,
            "conversion_rate": round(t["purchase_sessions"] / t["sessions"] * 100, 2) if t["sessions"] else 0.0,
            "checkout_start_rate": round(t["checkout_sessions"] / t["sessions"] * 100, 2) if t["sessions"] else 0.0,
            "checkout_completion_rate": round(t["purchase_sessions"] / t["checkout_sessions"] * 100, 2) if t["checkout_sessions"] else 0.0,
        }

    oc, op = overall(totals["current"]), overall(totals["previous"])
    lost_total = op["purchase_sessions"] - oc["purchase_sessions"]
    worst = min(devices.values(), key=lambda d: d["conv_pct"] if d["conv_pct"] is not None else 0, default=None)
    mobile = devices.get("mobile")
    mobile_lost_share = None
    if mobile and lost_total > 0:
        mobile_lost_share = round(-mobile["purchase_change"] / lost_total * 100, 1)
    if mobile and lost_total > 0:
        mobile["share_of_lost_purchases"] = mobile_lost_share
    F["devices"] = {
        "rows": list(devices.values()),
        "by_name": devices,
        "overall": {
            "cur": oc, "prev": op,
            "conv_pp": round(oc["conversion_rate"] - op["conversion_rate"], 2),
            "conv_pct": _pct(oc["conversion_rate"], op["conversion_rate"]),
            "sessions_change": oc["sessions"] - op["sessions"],
            "sessions_pct": _pct(oc["sessions"], op["sessions"]),
            "purchase_change": oc["purchase_sessions"] - op["purchase_sessions"],
            "lost_purchases": lost_total,
            "checkout_completion_pp": round(oc["checkout_completion_rate"] - op["checkout_completion_rate"], 2),
        },
        "mobile": mobile,
        "desktop": devices.get("desktop"),
        "tablet": devices.get("tablet"),
        "worst_device": worst["device"] if worst else None,
        "mobile_share_of_lost_purchases": mobile_lost_share,
    }


def _cancellations(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    rows = results.get("cancellations", [])
    by: dict[tuple[bool, str], dict[str, Any]] = {}
    for r in rows:
        by[(bool(r["has_laptop"]), r["period"])] = r
    out: dict[str, Any] = {}
    for key, flag in (("laptop", True), ("other", False)):
        c, p = by.get((flag, "current")), by.get((flag, "previous"))
        if not c or not p:
            continue
        out[key] = {
            "orders_cur": int(c["orders"]), "cancelled_cur": int(c["cancelled_orders"]), "rate_cur": to_float(c["cancellation_rate"]),
            "orders_prev": int(p["orders"]), "cancelled_prev": int(p["cancelled_orders"]), "rate_prev": to_float(p["cancellation_rate"]),
        }
        out[key]["cancelled_delta"] = out[key]["cancelled_cur"] - out[key]["cancelled_prev"]
        out[key]["rate_pp"] = round(out[key]["rate_cur"] - out[key]["rate_prev"], 2)
        out[key]["rate_pct"] = _pct(out[key]["rate_cur"], out[key]["rate_prev"])
        out[key]["orders_pct"] = _pct(out[key]["orders_cur"], out[key]["orders_prev"])
    if "laptop" in out and "other" in out:
        lap, oth = out["laptop"], out["other"]
        tc, tp = lap["cancelled_cur"] + oth["cancelled_cur"], lap["cancelled_prev"] + oth["cancelled_prev"]
        oc_, op_ = lap["orders_cur"] + oth["orders_cur"], lap["orders_prev"] + oth["orders_prev"]
        out["overall"] = {
            "orders_cur": oc_, "cancelled_cur": tc, "rate_cur": round(tc / oc_ * 100, 2) if oc_ else 0.0,
            "orders_prev": op_, "cancelled_prev": tp, "rate_prev": round(tp / op_ * 100, 2) if op_ else 0.0,
            "cancelled_delta": tc - tp, "orders_pct": _pct(oc_, op_),
        }
        out["overall"]["rate_pp"] = round(out["overall"]["rate_cur"] - out["overall"]["rate_prev"], 2)
        out["laptop"]["share_of_cancel_increase"] = round(lap["cancelled_delta"] / (tc - tp) * 100, 1) if tc != tp else None
        out["laptop"]["share_of_all_cancellations"] = round(lap["cancelled_cur"] / tc * 100, 1) if tc else None
    reasons = sorted(results.get("cancel_reasons", []), key=lambda r: -(int(r["laptop_orders"]) + int(r["other_orders"])))
    out["reasons"] = [
        {"reason": r["cancel_reason"], "laptop": int(r["laptop_orders"]), "other": int(r["other_orders"]),
         "total": int(r["laptop_orders"]) + int(r["other_orders"])}
        for r in reasons
    ]
    lap_reasons = sorted(out["reasons"], key=lambda r: -r["laptop"])
    oth_reasons = sorted(out["reasons"], key=lambda r: -r["other"])
    out["laptop_reasons"] = lap_reasons
    out["other_reasons"] = oth_reasons
    out["top_laptop_reason"] = lap_reasons[0] if lap_reasons else None
    out["top_other_reason"] = oth_reasons[0] if oth_reasons else None
    F["cancellations"] = out


def _refunds(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    cur_net = F.get("headline", {}).get("net_cur", 0.0)
    pairs = _pair(results.get("refunds_by_category", []), "category")
    by_cat = []
    for name, d in pairs.items():
        c, p = d.get("current"), d.get("previous")
        ca, pa = to_float(c["refund_amount"]) if c else 0.0, to_float(p["refund_amount"]) if p else 0.0
        by_cat.append({
            "name": name, "cur": round2(ca), "prev": round2(pa), "change": round2(ca - pa),
            "cur_count": int(c["refunds_count"]) if c else 0, "prev_count": int(p["refunds_count"]) if p else 0,
            "share_of_cur": round(ca / cur_net * 100, 1) if cur_net else 0.0,
        })
    by_cat.sort(key=lambda x: -x["cur"])
    top_products = [
        {"name": r["product"], "category": r["category"], "count": int(r["refunds_count"]),
         "amount": round2(r["refund_amount"]), "avg": round2(r["avg_refund"])}
        for r in results.get("refund_top_products", [])
    ]
    reasons = [
        {"reason": r["reason"], "laptop_count": int(r["laptop_refunds"]), "laptop_amount": round2(r["laptop_amount"]),
         "other_count": int(r["other_refunds"]), "other_amount": round2(r["other_amount"])}
        for r in results.get("refund_reasons", [])
    ]
    reasons.sort(key=lambda r: -r["laptop_amount"])
    out: dict[str, Any] = {"by_category": by_cat, "top_products": top_products, "reasons": reasons}
    out["laptop"] = next((c for c in by_cat if c["name"] == "Laptops"), None)
    total_cur = sum(c["cur"] for c in by_cat)
    total_prev = sum(c["prev"] for c in by_cat)
    out["cur_total"] = round2(total_cur)
    out["prev_total"] = round2(total_prev)
    out["cur_count"] = sum(c["cur_count"] for c in by_cat)
    out["prev_count"] = sum(c["prev_count"] for c in by_cat)
    for c in by_cat:
        c["share_of_refunds"] = round(c["cur"] / total_cur * 100, 1) if total_cur else 0.0
    if out["laptop"] and total_cur:
        out["laptop"]["share_of_cur_refunds"] = round(out["laptop"]["cur"] / total_cur * 100, 1)
        out["laptop"]["share_of_refund_increase"] = round(out["laptop"]["change"] / (total_cur - total_prev) * 100, 1) if total_cur != total_prev else None
    out["other_cur"] = round2(total_cur - (out["laptop"]["cur"] if out["laptop"] else 0.0))
    out["other_prev"] = round2(total_prev - (out["laptop"]["prev"] if out["laptop"] else 0.0))
    out["total_change"] = round2(total_cur - total_prev)
    out["total_pct"] = _pct(total_cur, total_prev)
    quality = [r for r in reasons if r["reason"] in ("damaged", "quality_issue", "not_as_described")]
    out["quality"] = {
        "count": sum(r["laptop_count"] for r in quality),
        "amount": round2(sum(r["laptop_amount"] for r in quality)),
        "laptop_count": out["laptop"]["cur_count"] if out["laptop"] else 0,
        "share_of_amount": round(sum(r["laptop_amount"] for r in quality) / out["laptop"]["cur"] * 100, 1) if out["laptop"] and out["laptop"]["cur"] else None,
    }
    by_reason = {r["reason"]: r for r in reasons}
    out["by_reason"] = by_reason
    top = top_products[0] if top_products else None
    out["top_product"] = top
    if top is not None:
        top = {**top}
        top["share_of_total"] = round(top["amount"] / total_cur * 100, 1) if total_cur else 0.0
        top["share_of_laptop"] = round(top["amount"] / out["laptop"]["cur"] * 100, 1) if out.get("laptop") and out["laptop"]["cur"] else None
        out["top_product"] = top
    top_reasons = [
        {"reason": r["reason"], "count": int(r["refunds_count"]), "amount": round2(r["refund_amount"])}
        for r in results.get("refund_top_reasons", [])
    ]
    out["top_product_reasons"] = top_reasons
    if top_reasons:
        q_amt = sum(r["amount"] for r in top_reasons if r["reason"] in ("damaged", "quality_issue", "not_as_described"))
        out["top_product_quality_amount"] = round2(q_amt)
        out["top_product_quality_share"] = round(q_amt / top["amount"] * 100, 1) if top and top["amount"] else None
    F["refunds"] = out


def _payments(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    rows = results.get("payment_failures", [])
    tot = {"current": {"payments": 0, "failed": 0}, "previous": {"payments": 0, "failed": 0}}
    by_dev: dict[str, dict[str, dict[str, int]]] = {}
    by_ch: dict[str, dict[str, dict[str, int]]] = {}
    for r in rows:
        p = r["period"]
        if p not in tot:
            continue
        pay, fail = int(r["payments"]), int(r["failed_payments"])
        tot[p]["payments"] += pay
        tot[p]["failed"] += fail
        by_dev.setdefault(r["device"], {"current": {"payments": 0, "failed": 0}, "previous": {"payments": 0, "failed": 0}})[p]["payments"] += pay
        by_dev[r["device"]][p]["failed"] += fail
        by_ch.setdefault(r["channel"], {"current": {"payments": 0, "failed": 0}, "previous": {"payments": 0, "failed": 0}})[p]["payments"] += pay
        by_ch[r["channel"]][p]["failed"] += fail

    def rate(d: dict[str, int]) -> float:
        return round(d["failed"] / d["payments"] * 100, 2) if d["payments"] else 0.0

    out: dict[str, Any] = {
        "cur_total": tot["current"]["payments"], "cur_failed": tot["current"]["failed"], "rate_cur": rate(tot["current"]),
        "prev_total": tot["previous"]["payments"], "prev_failed": tot["previous"]["failed"], "rate_prev": rate(tot["previous"]),
    }
    out["pp"] = round(out["rate_cur"] - out["rate_prev"], 2)
    out["by_device"] = [
        {"device": dev, "cur": rate(d["current"]), "prev": rate(d["previous"]),
         "cur_failed": d["current"]["failed"], "cur_total": d["current"]["payments"],
         "prev_failed": d["previous"]["failed"], "prev_total": d["previous"]["payments"]}
        for dev, d in sorted(by_dev.items())
    ]
    out["by_channel"] = {ch: {"cur": rate(d["current"]), "prev": rate(d["previous"]), "cur_failed": d["current"]["failed"], "cur_total": d["current"]["payments"], "prev_failed": d["previous"]["failed"], "prev_total": d["previous"]["payments"]} for ch, d in by_ch.items()}
    reasons: dict[str, int] = {}
    for r in results.get("payment_failure_reasons", []):
        reasons[r["failure_reason"]] = reasons.get(r["failure_reason"], 0) + int(r["failed_payments"])
    out["reasons"] = [{"reason": k, "failed": v} for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])]
    out["reasons_total"] = sum(reasons.values())
    F["payments"] = out


def _tickets(F: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> None:
    pairs = _pair(results.get("tickets", []), "category")
    items = []
    for name, d in pairs.items():
        c, p = d.get("current"), d.get("previous")
        cn, pn = int(c["tickets"]) if c else 0, int(p["tickets"]) if p else 0
        items.append({"category": name, "cur": cn, "prev": pn, "change": cn - pn, "pct": _pct(cn, pn)})
    items.sort(key=lambda x: -x["change"])
    cur_total, prev_total = sum(i["cur"] for i in items), sum(i["prev"] for i in items)
    by_cat = {i["category"]: i for i in items}
    F["tickets"] = {
        "rows": items, "cur_total": cur_total, "prev_total": prev_total, "change": cur_total - prev_total,
        "pct": _pct(cur_total, prev_total), "by_category": by_cat,
    }


def detect_scenarios(F: dict[str, Any]) -> list[str]:
    """Tag the planted anomaly patterns that are present in the facts."""
    tags: list[str] = []
    h = F.get("headline", {})
    lap = F.get("laptops")
    if h and lap and (h.get("net_change") or 0) < 0:
        if lap["name"] == "Laptops" and (lap.get("pct") or 0) <= -20 and (lap.get("share_of_change") or 0) >= 50:
            tags.append("laptops_category")
    can = F.get("cancellations", {})
    cl, co, co_all = can.get("laptop"), can.get("other"), can.get("overall")
    if cl and co_all:
        if (co_all.get("rate_pp") or 0) >= 2 or ((cl.get("rate_prev") or 0) > 0 and cl["rate_cur"] >= 2 * cl["rate_prev"] and cl["rate_pp"] >= 5):
            tags.append("cancellation_increase")
        top = can.get("top_laptop_reason")
        if top and top["reason"] == "out_of_stock" and top["laptop"] >= 10:
            tags.append("out_of_stock_cancellations")
    ref = F.get("refunds", {})
    if h and (h.get("ref_pct") or 0) >= 50 and (h.get("ref_change") or 0) >= 5000:
        tags.append("refund_increase")
    top = ref.get("top_product")
    if top and top.get("name") == "NovaBook Pro 14" and (ref.get("top_product_quality_share") or 0) >= 50:
        tags.append("novabook_pro_14_quality")
    dev = F.get("devices", {})
    worst = dev.get("worst_device")
    wd = dev.get("by_name", {}).get(worst) if worst else None
    if wd and (wd.get("conv_pct") or 0) <= -15 and wd["checkout_completion_pp"] <= -3 and (wd.get("share_of_lost_purchases") or 0) >= 60:
        tags.append("mobile_checkout_drop") if worst == "mobile" else tags.append(f"{worst}_checkout_drop")
    pay = F.get("payments", {})
    tk = F.get("tickets", {}).get("by_category", {}).get("payment", {})
    if pay and (pay.get("pp") or 0) >= 1 and (tk.get("pct") or 0) >= 50:
        tags.append("payment_friction")
    return tags


# --------------------------------------------------------------------------- charts
def build_charts(results: dict[str, list[dict[str, Any]]], F: dict[str, Any]) -> dict[str, dict[str, Any]]:
    charts: dict[str, dict[str, Any]] = {}
    p_cur, p_prev = F["period"]["label"], F["previous"]["label"]

    monthly = F.get("monthly", [])
    if monthly:
        charts["monthly"] = {
            "id": "monthly", "title": "Monthly revenue — trailing 12 months", "type": "line", "unit": "currency",
            "x_key": "label",
            "data": [{"label": r["label"], "net_revenue": r["net_revenue"], "gross_revenue": r["gross_revenue"], "refunds": r["refunds"]} for r in monthly],
            "series": [{"key": "net_revenue", "label": "Net revenue"}, {"key": "gross_revenue", "label": "Gross revenue"}],
        }

    cats = sorted(F.get("categories", []), key=lambda c: -c["cur_net"])
    if cats:
        charts["category"] = {
            "id": "category", "title": f"Net revenue by category: {p_cur} vs {p_prev}", "type": "comparison", "unit": "currency",
            "x_key": "label",
            "data": [{"label": c["name"], "current": c["cur_net"], "previous": c["prev_net"], "change": c["change"], "delta_pct": c["pct"]} for c in cats],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }

    decl = F.get("products", {}).get("decliners", [])[:8]
    if decl:
        charts["products_decline"] = {
            "id": "products_decline", "title": f"Largest product net-revenue declines ({p_cur} vs {p_prev})", "type": "bar", "unit": "currency",
            "x_key": "label",
            "data": [{"label": d["name"], "value": d["change"], "previous": d["prev"], "current": d["cur"]} for d in decl],
            "series": [{"key": "value", "label": "Change in net revenue"}],
        }

    devs = F.get("devices", {}).get("by_name", {})
    if devs:
        order = ["desktop", "mobile", "tablet"]
        rows = [devs[d] for d in order if d in devs]
        charts["conversion"] = {
            "id": "conversion", "title": f"Conversion rate by device: {p_cur} vs {p_prev}", "type": "comparison", "unit": "percent",
            "x_key": "label",
            "data": [{"label": d["device"].capitalize(), "current": d["cur"]["conversion_rate"], "previous": d["prev"]["conversion_rate"],
                      "change_pp": d["conv_pp"], "delta_pct": d["conv_pct"]} for d in rows],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }
        charts["checkout_completion"] = {
            "id": "checkout_completion", "title": f"Checkout completion rate by device (purchases ÷ checkout starts)", "type": "comparison", "unit": "percent",
            "x_key": "label",
            "data": [{"label": d["device"].capitalize(), "current": d["cur"]["checkout_completion_rate"], "previous": d["prev"]["checkout_completion_rate"],
                      "change_pp": d["checkout_completion_pp"], "delta_pct": d["checkout_completion_pct"]} for d in rows],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }

    ref = F.get("refunds", {})
    if ref.get("by_category"):
        charts["refunds_by_category"] = {
            "id": "refunds_by_category", "title": f"Approved refunds by category: {p_cur} vs {p_prev}", "type": "comparison", "unit": "currency",
            "x_key": "label",
            "data": [{"label": c["name"], "current": c["cur"], "previous": c["prev"], "change": c["change"]} for c in ref["by_category"]],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }
    if ref.get("top_products"):
        charts["refund_top_products"] = {
            "id": "refund_top_products", "title": f"Top refunded products, {p_cur}", "type": "bar", "unit": "currency",
            "x_key": "label",
            "data": [{"label": t["name"], "value": t["amount"], "count": t["count"]} for t in ref["top_products"][:6]],
            "series": [{"key": "value", "label": "Refund amount"}],
        }
    if ref.get("reasons"):
        charts["refund_reasons"] = {
            "id": "refund_reasons", "title": f"Laptop refund amount by reason, {p_cur}", "type": "bar", "unit": "currency",
            "x_key": "label",
            "data": [{"label": r["reason"].replace("_", " "), "value": r["laptop_amount"], "count": r["laptop_count"]} for r in ref["reasons"] if r["laptop_amount"] > 0],
            "series": [{"key": "value", "label": "Laptop refund amount"}],
        }

    can = F.get("cancellations", {})
    if can.get("laptop") and can.get("other"):
        charts["cancellations"] = {
            "id": "cancellations", "title": f"Order cancellation rate: laptop vs other orders", "type": "comparison", "unit": "percent",
            "x_key": "label",
            "data": [
                {"label": "Laptop orders", "current": can["laptop"]["rate_cur"], "previous": can["laptop"]["rate_prev"],
                 "change_pp": can["laptop"]["rate_pp"], "delta_pct": can["laptop"]["rate_pct"]},
                {"label": "Other orders", "current": can["other"]["rate_cur"], "previous": can["other"]["rate_prev"],
                 "change_pp": can["other"]["rate_pp"], "delta_pct": can["other"]["rate_pct"]},
                {"label": "All orders", "current": can["overall"]["rate_cur"], "previous": can["overall"]["rate_prev"],
                 "change_pp": can["overall"]["rate_pp"], "delta_pct": _pct(can["overall"]["rate_cur"], can["overall"]["rate_prev"])},
            ],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }
        if can.get("reasons"):
            charts["cancel_reasons"] = {
                "id": "cancel_reasons", "title": f"Cancelled laptop orders by reason, {p_cur}", "type": "bar", "unit": "number",
                "x_key": "label",
                "data": [{"label": r["reason"].replace("_", " "), "value": r["laptop"], "other": r["other"]} for r in sorted(can["reasons"], key=lambda r: -r["laptop"])],
                "series": [{"key": "value", "label": "Cancelled laptop orders"}],
            }

    pay = F.get("payments", {})
    if pay.get("by_device"):
        charts["payment_failures"] = {
            "id": "payment_failures", "title": f"Payment failure rate by device: {p_cur} vs {p_prev}", "type": "comparison", "unit": "percent",
            "x_key": "label",
            "data": [{"label": d["device"].capitalize(), "current": d["cur"], "previous": d["prev"]} for d in pay["by_device"]],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }

    regs = F.get("regions", {}).get("rows", [])
    if regs:
        charts["region"] = {
            "id": "region", "title": f"Net revenue by region: {p_cur} vs {p_prev}", "type": "comparison", "unit": "currency",
            "x_key": "label",
            "data": [{"label": r["name"], "current": r["cur"], "previous": r["prev"], "change": r["change"], "delta_pct": r["pct"]} for r in regs],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }
    segs = F.get("segments", {}).get("rows", [])
    if segs:
        charts["segment"] = {
            "id": "segment", "title": f"Net revenue by customer segment: {p_cur} vs {p_prev}", "type": "comparison", "unit": "currency",
            "x_key": "label",
            "data": [{"label": s["name"], "current": s["cur"], "previous": s["prev"], "change": s["change"], "delta_pct": s["pct"]} for s in segs],
            "series": [{"key": "current", "label": p_cur}, {"key": "previous", "label": p_prev}],
        }
    return charts


FOCUS_CHARTS: dict[str, list[str]] = {
    "revenue_drop": ["monthly", "category", "cancellations", "conversion", "checkout_completion", "refunds_by_category", "refund_top_products"],
    "general": ["monthly", "category", "cancellations", "conversion", "checkout_completion", "refunds_by_category", "refund_top_products"],
    "profit": ["monthly", "category", "refunds_by_category", "cancellations"],
    "category": ["category", "products_decline", "cancellations", "refunds_by_category", "monthly"],
    "conversion": ["conversion", "checkout_completion", "payment_failures", "monthly"],
    "traffic": ["conversion", "checkout_completion", "monthly"],
    "refunds": ["refunds_by_category", "refund_top_products", "refund_reasons", "monthly"],
    "product_refunds": ["refund_top_products", "refund_reasons", "monthly"],
    "cancellations": ["cancellations", "cancel_reasons", "payment_failures", "monthly"],
}

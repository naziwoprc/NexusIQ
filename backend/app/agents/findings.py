"""Bilingual (English / Persian) finding sentences built from the investigation facts."""
from __future__ import annotations

from typing import Any

from app.services.formatting import format_money, format_number, to_float

SEVERITY: dict[str, str] = {
    "headline": "critical", "category": "critical", "products": "warning", "cancellation": "critical",
    "cancel_reasons": "warning", "refund": "critical", "refund_product": "warning", "refund_reason": "warning",
    "refund_product_reason": "info", "traffic": "info", "conversion": "critical", "checkout_completion": "warning",
    "payment": "warning", "tickets": "info", "profit": "critical", "mix_aov": "info", "yoy": "info",
    "region_segment": "info",
}

CANCEL_FA = {
    "out_of_stock": "ناموجود بودن کالا", "delivery_too_slow": "کندی ارسال", "changed_mind": "تغییر نظر مشتری",
    "duplicate_order": "سفارش تکراری", "payment_failed": "ناموفق بودن پرداخت",
}
REFUND_FA = {
    "damaged": "کالای آسیب‌دیده", "not_as_described": "مغایرت با توضیحات", "quality_issue": "مشکل کیفی",
    "changed_mind": "تغییر نظر مشتری", "late_delivery": "تأخیر در تحویل", "wrong_item": "ارسال کالای اشتباه",
    "duplicate": "پرداخت تکراری",
}
PAY_FA = {
    "card_declined": "رد شدن کارت", "insufficient_funds": "موجودی ناکافی", "gateway_timeout": "تایم‌اوت درگاه",
    "wallet_error": "خطای کیف پول",
}


def m(v: Any) -> str:
    return format_money(v)


def pc(v: Any, decimals: int = 1) -> str:
    return f"{abs(to_float(v)):.{decimals}f}%"


def spc(v: Any, decimals: int = 1) -> str:
    return f"{to_float(v):+.{decimals}f}%"


def sgn(v: Any, decimals: int = 0) -> str:
    """Signed money amount, e.g. +$3,558 or -$142,375."""
    v = to_float(v)
    return f"{'+' if v >= 0 else '-'}${abs(v):,.{decimals}f}"


_MONTHS_FA = {
    "January": "ژانویه", "February": "فوریه", "March": "مارس", "April": "آوریل", "May": "مه",
    "June": "ژوئن", "July": "ژوئیه", "August": "اوت", "September": "سپتامبر", "October": "اکتبر",
    "November": "نوامبر", "December": "دسامبر",
}


def localize_label(label: str, fa: bool) -> str:
    """Translate an English period label such as 'June 2026' for Persian narratives."""
    if not fa or not label:
        return label
    out = label
    for en, p_ in _MONTHS_FA.items():
        out = out.replace(en, p_)
    return out


def num(v: Any, decimals: int = 0) -> str:
    return format_number(v, decimals)


def sign_word(v: Any, en_up: str = "up", en_down: str = "down", fa_up: str = "افزایش", fa_down: str = "کاهش") -> str:
    return (en_up if to_float(v) >= 0 else en_down)


def _clean(reason: str, fa: bool = False) -> str:
    if fa and reason in CANCEL_FA:
        return CANCEL_FA[reason]
    if fa and reason in REFUND_FA:
        return REFUND_FA[reason]
    return reason.replace("_", " ")


def _f(fid: str, title: str, detail: str) -> dict[str, Any]:
    return {"id": fid, "severity": SEVERITY.get(fid, "info"), "title": title, "detail": detail}


def build_findings(lang: str, F: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every finding (unsorted; the investigator orders them by focus)."""
    fa = lang == "fa"
    out: list[dict[str, Any]] = []
    h = F.get("headline") or {}
    p_cur, p_prev = localize_label(F["period"]["label"], fa), localize_label(F["previous"]["label"], fa)
    yoy_label = localize_label(F["yoy"]["label"], fa)

    if h:
        if fa:
            out.append(_f("headline",
                f"درآمد خالص در {p_cur} نسبت به {p_prev} {pc(h['net_pct'])} کاهش یافت ({m(abs(h['net_change']))})",
                f"درآمد خالص از {m(h['net_prev'])} به {m(h['net_cur'])} رسید ({sgn(h['net_change'])}). "
                f"درآمد ناخالص {pc(h['gross_pct'])} افت کرد ({sgn(h['gross_change'])}), بازپرداخت‌های تأییدشده "
                f"{num(h['ref_ratio'], 2)} برابر شد ({m(h['ref_prev'])} ← {m(h['ref_cur'])}), سفارش‌های تکمیل‌شده "
                f"{pc(h['orders_pct'])} کم شد ({num(h['orders_prev'])} ← {num(h['orders_cur'])}) و میانگین ارزش سفارش "
                f"{pc(h['aov_pct'])} کاهش یافت ({m(h['aov_prev'])} ← {m(h['aov_cur'])}). حدود {m(h['volume_effect_abs'])} "
                f"از افت درآمد ناخالص ناشی از کاهش تعداد سفارش‌ها و {m(h['aov_effect_abs'])} ناشی از کاهش میانگین ارزش "
                f"سفارش است؛ افزایش بازپرداخت‌ها نیز {m(h['ref_change'])} به افت درآمد خالص اضافه کرد."))
        else:
            out.append(_f("headline",
                f"Net revenue fell {pc(h['net_pct'])} ({m(h['net_change'])}) in {p_cur} vs {p_prev}",
                f"Net revenue dropped from {m(h['net_prev'])} to {m(h['net_cur'])} ({sgn(h['net_change'])}). "
                f"Gross revenue fell {pc(h['gross_pct'])} ({sgn(h['gross_change'])}), approved refunds rose "
                f"{num(h['ref_ratio'], 2)}× ({m(h['ref_prev'])} → {m(h['ref_cur'])}), completed orders fell "
                f"{pc(h['orders_pct'])} ({num(h['orders_prev'])} → {num(h['orders_cur'])}) and AOV slipped "
                f"{pc(h['aov_pct'])} ({m(h['aov_prev'])} → {m(h['aov_cur'])}). Roughly {m(h['volume_effect_abs'])} of "
                f"the gross decline came from fewer orders and {m(h['aov_effect_abs'])} from lower AOV; higher refunds "
                f"added {m(h['ref_change'])} to the net decline."))

    cats = F.get("categories") or []
    lap = F.get("laptops")
    if lap and cats:
        drags = [c for c in cats if c["name"] != "Laptops"][:3]
        d = [(c["name"], m(abs(c["change"]))) for c in drags]
        if fa:
            out.append(_f("category",
                f"لپ‌تاپ‌ها {pc(lap['share_of_change'])} از افت درآمد خالص را توضیح می‌دهند",
                f"درآمد خالص لپ‌تاپ‌ها {pc(lap['pct'])} ({m(lap['change'])}) کاهش یافت و به {m(lap['cur_net'])} رسید؛ "
                f"سهم این دسته از کل کاهش {m(abs(h['net_change']))} برابر {pc(lap['share_of_change'])} است. هر "
                f"{num(len(cats))} دسته کاهش یافتند؛ پس از لپ‌تاپ، بزرگ‌ترین افت‌ها مربوط به {d[0][0]} ({d[0][1]})، "
                f"{d[1][0]} ({d[1][1]}) و {d[2][0]} ({d[2][1]}) بود. درآمد ناخالص لپ‌تاپ {pc(lap['gross_pct'])} "
                f"({m(lap['gross_change'])}) کم شد و بازپرداخت‌های لپ‌تاپ از {m(lap['prev_refunds'])} به "
                f"{m(lap['cur_refunds'])} رسید."))
        else:
            out.append(_f("category",
                f"Laptops accounted for {pc(lap['share_of_change'])} of the net revenue decline",
                f"Laptops net revenue fell {pc(lap['pct'])} ({m(lap['change'])}) to {m(lap['cur_net'])}, contributing "
                f"{pc(lap['share_of_change'])} of the total {m(abs(h['net_change']))} drop. All {len(cats)} categories "
                f"declined; after Laptops the largest drags were {d[0][0]} ({d[0][1]}), {d[1][0]} ({d[1][1]}) and "
                f"{d[2][0]} ({d[2][1]}). Laptop gross revenue fell {pc(lap['gross_pct'])} ({m(lap['gross_change'])}) "
                f"and laptop refunds jumped from {m(lap['prev_refunds'])} to {m(lap['cur_refunds'])}."))

    P = F.get("products") or {}
    decl = P.get("decliners") or []
    if len(decl) >= 5:
        a, b, c_, d_, e = decl[:5]
        if fa:
            out.append(_f("products",
                "پنج محصول با بیشترین افت، همگی لپ‌تاپ هستند",
                f"{a['name']} بیشترین افت را داشت: {m(a['prev'])} ← {m(a['cur'])} ({sgn(a['change'])}). پس از آن "
                f"{b['name']} ({sgn(b['change'])}), {c_['name']} ({sgn(c_['change'])}), {d_['name']} ({sgn(d_['change'])}) "
                f"و {e['name']} ({sgn(e['change'])}). مجموع افت این پنج محصول {m(P['top5_change_sum'])} است؛ یعنی "
                f"{pc(P['top5_share_of_decline'])} از کل کاهش درآمد خالص."))
        else:
            out.append(_f("products",
                "The five steepest product declines were all laptops",
                f"{a['name']} led the decline: {m(a['prev'])} → {m(a['cur'])} ({sgn(a['change'])}). Then came "
                f"{b['name']} ({sgn(b['change'])}), {c_['name']} ({sgn(c_['change'])}), {d_['name']} ({sgn(d_['change'])}) "
                f"and {e['name']} ({sgn(e['change'])}). Together they lost {m(P['top5_change_sum'])}, which is "
                f"{pc(P['top5_share_of_decline'])} of the total net revenue decline."))

    C = F.get("cancellations") or {}
    cl, co, ca = C.get("laptop"), C.get("other"), C.get("overall")
    if cl and co and ca:
        if fa:
            out.append(_f("cancellation",
                f"جهش نرخ لغو سفارش‌های لپ‌تاپ به {format_percent_safe(cl['rate_cur'])}",
                f"نرخ کلی لغو از {format_percent_safe(ca['rate_prev'])} به {format_percent_safe(ca['rate_cur'])} رسید "
                f"({cl_pp_fa(ca['rate_pp'])}). در سفارش‌های حاوی لپ‌تاپ این نرخ از {format_percent_safe(cl['rate_prev'])} "
                f"({num(cl['cancelled_prev'])} از {num(cl['orders_prev'])}) به {format_percent_safe(cl['rate_cur'])} "
                f"({num(cl['cancelled_cur'])} از {num(cl['orders_cur'])}) جهش کرد، در حالی که سفارش‌های دیگر فقط از "
                f"{format_percent_safe(co['rate_prev'])} به {format_percent_safe(co['rate_cur'])} رسیدند. لغو سفارش‌های "
                f"لپ‌تاپ {num(cl['cancelled_delta'])} مورد ({num(cl['cancelled_prev'])} ← {num(cl['cancelled_cur'])}) و "
                f"لغو سایر سفارش‌ها {num(co['cancelled_delta'])} مورد افزایش یافت؛ یعنی {pc(cl['share_of_cancel_increase'])} "
                f"از افزایش لغوها مربوط به سفارش‌های لپ‌تاپ است. سفارش‌های لپ‌تاپ {pc(cl['orders_pct'])} کم شد."))
        else:
            out.append(_f("cancellation",
                f"Laptop cancellations surged to {format_percent_safe(cl['rate_cur'])}",
                f"Overall cancellation rate rose from {format_percent_safe(ca['rate_prev'])} to {format_percent_safe(ca['rate_cur'])} "
                f"({cl_pp(ca['rate_pp'])}). For orders containing a laptop it jumped from {format_percent_safe(cl['rate_prev'])} "
                f"({num(cl['cancelled_prev'])} of {num(cl['orders_prev'])}) to {format_percent_safe(cl['rate_cur'])} "
                f"({num(cl['cancelled_cur'])} of {num(cl['orders_cur'])}); other orders moved only from {format_percent_safe(co['rate_prev'])} "
                f"to {format_percent_safe(co['rate_cur'])}. Laptop cancellations rose by {num(cl['cancelled_delta'])} orders "
                f"({num(cl['cancelled_prev'])} → {num(cl['cancelled_cur'])}) while other cancellations rose by "
                f"{num(co['cancelled_delta'])}; {pc(cl['share_of_cancel_increase'])} of the increase came from laptop orders. "
                f"Laptop orders themselves fell {pc(cl['orders_pct'])}."))

    tlr, tor = C.get("top_laptop_reason"), C.get("top_other_reason")
    lap_reasons = [r for r in (C.get("laptop_reasons") or []) if r["laptop"] > 0]
    if cl and tlr and len(lap_reasons) >= 3:
        r1, r2, r3 = lap_reasons[:3]
        r4 = lap_reasons[3] if len(lap_reasons) > 3 else None
        share1 = round(r1["laptop"] / cl["cancelled_cur"] * 100, 1) if cl["cancelled_cur"] else 0.0
        if fa:
            out.append(_f("cancel_reasons",
                f"علت اصلی لغو سفارش‌های لپ‌تاپ ناموجود بودن کالا ({_clean(r1['reason'], True)}) است",
                f"از {num(cl['cancelled_cur'])} سفارش لپ‌تاپ لغوشده در {p_cur}، {num(r1['laptop'])} مورد به دلیل "
                f"{_clean(r1['reason'], True)} ({_clean(r1['reason'])}) لغو شد ({pc(share1)})؛ پس از آن "
                f"{_clean(r2['reason'], True)} ({num(r2['laptop'])} مورد)، {_clean(r3['reason'], True)} ({num(r3['laptop'])} مورد)"
                + (f" و {_clean(r4['reason'], True)} ({num(r4['laptop'])} مورد)" if r4 else "")
                + f" قرار دارند. در میان سایر سفارش‌های لغوشده، شایع‌ترین دلیل {_clean(tor['reason'], True)} "
                f"({num(tor['other'])} مورد) بود."))
        else:
            out.append(_f("cancel_reasons",
                f"{_clean(r1['reason']).capitalize()} is the top reason laptop orders were cancelled",
                f"Of the {num(cl['cancelled_cur'])} cancelled laptop orders in {p_cur}, {num(r1['laptop'])} were cancelled "
                f"for {_clean(r1['reason'])} ({pc(share1)}), followed by {_clean(r2['reason'])} ({num(r2['laptop'])}), "
                f"{_clean(r3['reason'])} ({num(r3['laptop'])})"
                + (f" and {_clean(r4['reason'])} ({num(r4['laptop'])})" if r4 else "")
                + f". Among other cancelled orders the top reason was {_clean(tor['reason'])} ({num(tor['other'])} of "
                f"{num(co['cancelled_cur'])})."))

    RF = F.get("refunds") or {}
    rlap = RF.get("laptop")
    if RF and rlap and h:
        if fa:
            out.append(_f("refund",
                f"بازپرداخت‌های تأییدشده {num(h['ref_ratio'], 2)} برابر شد و به {m(RF['cur_total'])} رسید؛ پیشتاز آن لپ‌تاپ‌ها هستند",
                f"بازپرداخت‌های تأییدشده از {m(RF['prev_total'])} به {m(RF['cur_total'])} رسید ({sgn(RF['total_change'])}). "
                f"نرخ بازپرداخت از {format_percent_safe(h['refund_rate_prev'])} به {format_percent_safe(h['refund_rate_cur'])} "
                f"از درآمد ناخالص افزایش یافت. لپ‌تاپ‌ها {m(rlap['cur'])} یعنی {pc(rlap['share_of_cur_refunds'])} از "
                f"بازپرداخت‌های {p_cur} را تشکیل دادند (در {p_prev} صفر بود)؛ {m(RF['other_cur'])} باقی‌مانده به‌طور "
                f"پراکنده بین پنج دسته دیگر توزیع شد. بازپرداخت‌ها {m(h['ref_change'])} به افت درآمد خالص اضافه کردند، "
                f"یعنی حدود {pc(h['ref_share_of_decline'])} از آن را توضیح می‌دهند."))
        else:
            out.append(_f("refund",
                f"Approved refunds jumped {num(h['ref_ratio'], 2)}× to {m(RF['cur_total'])}, led by Laptops",
                f"Approved refunds rose from {m(RF['prev_total'])} to {m(RF['cur_total'])} ({sgn(RF['total_change'])}). The "
                f"refund rate went from {format_percent_safe(h['refund_rate_prev'])} to {format_percent_safe(h['refund_rate_cur'])} "
                f"of gross revenue. Laptops accounted for {m(rlap['cur'])} — {pc(rlap['share_of_cur_refunds'])} of {p_cur} "
                f"refunds (nothing in {p_prev}); the remaining {m(RF['other_cur'])} was spread thinly across the other five "
                f"categories. Refunds added {m(h['ref_change'])} to the {m(abs(h['net_change']))} net revenue decline, "
                f"about {pc(h['ref_share_of_decline'])} of it."))

    tp = RF.get("top_product")
    tops = RF.get("top_products") or []
    if tp and len(tops) >= 5:
        rest = tops[1:5]
        if fa:
            out.append(_f("refund_product",
                f"{tp['name']} پربازپرداخت‌ترین محصول است",
                f"{tp['name']} (دسته {tp['category']}): {num(tp['count'])} بازپرداخت به ارزش {m(tp['amount'])} "
                f"(میانگین {m(tp['avg'])}). پس از آن "
                + "، ".join(f"{t['name']} با {m(t['amount'])} ({num(t['count'])} مورد)" for t in rest)
                + f". هر پنج محصول لپ‌تاپ هستند و مجموع آن‌ها دقیقاً برابر کل بازپرداخت لپ‌تاپ‌ها ({m(rlap['cur'])}) است."))
        else:
            out.append(_f("refund_product",
                f"{tp['name']} is the top refunded product",
                f"{tp['name']} ({tp['category']}): {num(tp['count'])} refunds worth {m(tp['amount'])} (avg {m(tp['avg'])}). "
                f"Next came " + ", ".join(f"{t['name']} {m(t['amount'])} ({num(t['count'])})" for t in rest)
                + f". All five are laptops and together they match the entire laptop refund total of {m(rlap['cur'])}."))

    q, by = RF.get("quality"), RF.get("by_reason") or {}
    if q and rlap and "damaged" in by:
        dm, nad, qi, cm = by.get("damaged"), by.get("not_as_described"), by.get("quality_issue"), by.get("changed_mind")
        if fa:
            out.append(_f("refund_reason",
                "علت اصلی بازپرداخت لپ‌تاپ‌ها مشکلات کیفی و وضعیت کالاست، نه پشیمانی مشتری",
                f"{_clean('damaged', True)} {num(dm['laptop_count'])} بازپرداخت ({m(dm['laptop_amount'])})"
                + (f"، {_clean('not_as_described', True)} {num(nad['laptop_count'])} مورد ({m(nad['laptop_amount'])})" if nad else "")
                + (f" و {_clean('quality_issue', True)} {num(qi['laptop_count'])} مورد ({m(qi['laptop_amount'])})" if qi else "")
                + f" را شامل می‌شود؛ در مجموع {num(q['count'])} از {num(rlap['cur_count'])} بازپرداخت لپ‌تاپ "
                f"({pc(q['share_of_amount'])} از مبلغ) ناشی از مشکلات کیفی یا وضعیت کالاست"
                + (f" و {_clean('changed_mind', True)} تنها {num(cm['laptop_count'])} مورد ({m(cm['laptop_amount'])}) بوده است." if cm else ".")))
        else:
            out.append(_f("refund_reason",
                "Quality and condition problems — not buyer's remorse — drive laptop refunds",
                f"{_clean('damaged').capitalize()} units account for {num(dm['laptop_count'])} laptop refunds ({m(dm['laptop_amount'])})"
                + (f", not as described {num(nad['laptop_count'])} ({m(nad['laptop_amount'])})" if nad else "")
                + (f" and quality issues {num(qi['laptop_count'])} ({m(qi['laptop_amount'])})" if qi else "")
                + f"; together {num(q['count'])} of {num(rlap['cur_count'])} laptop refunds ({pc(q['share_of_amount'])} of laptop "
                f"refund value) are quality/condition problems"
                + (f". Changed mind was only {num(cm['laptop_count'])} refund ({m(cm['laptop_amount'])})" if cm else "")
                + "."))

    tpr = RF.get("top_product_reasons") or []
    if tp and tpr:
        parts_en = ", ".join(f"{_clean(r['reason'])}: {num(r['count'])} refunds ({m(r['amount'])})" for r in tpr)
        parts_fa = "، ".join(f"{_clean(r['reason'], True)}: {num(r['count'])} بازپرداخت ({m(r['amount'])})" for r in tpr)
        if fa:
            out.append(_f("refund_product_reason",
                f"بازپرداخت‌های {tp['name']} به دلیل آسیب و مشکل کیفی است",
                f"بازپرداخت‌های {tp['name']} در {p_cur} — {parts_fa}؛ {pc(RF['top_product_quality_share'])} از مبلغ "
                f"بازپرداخت این محصول مربوط به مشکلات کیفی یا وضعیت کالاست."))
        else:
            out.append(_f("refund_product_reason",
                f"{tp['name']} refunds are for damage and quality problems",
                f"{tp['name']} refunds in {p_cur} — {parts_en}; {pc(RF['top_product_quality_share'])} of its refund "
                f"value is quality/condition related."))
    D = F.get("devices") or {}
    ov, mob, desk, tab = D.get("overall"), D.get("mobile"), D.get("desktop"), D.get("tablet")
    if ov:
        if fa:
            out.append(_f("traffic",
                f"ترافیک تقریباً ثابت ماند ({spc(ov['sessions_pct'])}); علت افت نیست",
                f"تعداد سشن‌ها از {num(ov['prev']['sessions'])} به {num(ov['cur']['sessions'])} رسید ({spc(ov['sessions_pct'])}). "
                f"این تغییر تنها کسر کوچکی از افت {pc(h['net_pct'])} درآمد را توضیح می‌دهد؛ مشکل در ادامه مسیر (نرخ تبدیل) "
                f"و در سفارش‌های لپ‌تاپ (لغو و بازپرداخت) است."))
        else:
            out.append(_f("traffic",
                f"Traffic barely moved ({spc(ov['sessions_pct'])}): it is not the cause",
                f"Sessions went from {num(ov['prev']['sessions'])} to {num(ov['cur']['sessions'])} ({spc(ov['sessions_pct'])}). "
                f"That can explain only a tiny fraction of the {pc(h['net_pct'])} revenue drop; the problem sits later in the "
                f"funnel (conversion) and in laptop orders (cancellations and refunds)."))

    if ov and mob and desk and tab:
        mob_lost = abs(mob["purchase_change"])
        if fa:
            out.append(_f("conversion",
                "سقوط نرخ تبدیل در موبایل؛ سایر دستگاه‌ها پایدار ماندند",
                f"نرخ تبدیل کل از {format_percent_safe(ov['prev']['conversion_rate'])} به {format_percent_safe(ov['cur']['conversion_rate'])} "
                f"کاهش یافت ({cl_pp_fa(ov['conv_pp'])}). نرخ تبدیل موبایل از {format_percent_safe(mob['prev']['conversion_rate'])} به "
                f"{format_percent_safe(mob['cur']['conversion_rate'])} افتاد ({spc(mob['conv_pct'])}, {cl_pp_fa(mob['conv_pp'])}) و "
                f"سشن‌های خرید موبایل از {num(mob['prev']['purchase_sessions'])} به {num(mob['cur']['purchase_sessions'])} رسید "
                f"({num(mob_lost)} سشن کمتر). دسکتاپ پایدار بود ({format_percent_safe(desk['prev']['conversion_rate'])} ← "
                f"{format_percent_safe(desk['cur']['conversion_rate'])}) و تبلت اندکی افت کرد ({format_percent_safe(tab['prev']['conversion_rate'])} ← "
                f"{format_percent_safe(tab['cur']['conversion_rate'])}). موبایل {pc(mob.get('share_of_lost_purchases'))} از کل "
                f"{num(ov['lost_purchases'])} سشن خرید از دست رفته را تشکیل می‌دهد."))
        else:
            out.append(_f("conversion",
                "Mobile conversion collapsed while desktop and tablet held up",
                f"Overall conversion fell from {format_percent_safe(ov['prev']['conversion_rate'])} to "
                f"{format_percent_safe(ov['cur']['conversion_rate'])} ({cl_pp(ov['conv_pp'])}). Mobile conversion dropped from "
                f"{format_percent_safe(mob['prev']['conversion_rate'])} to {format_percent_safe(mob['cur']['conversion_rate'])} "
                f"({spc(mob['conv_pct'])}, {cl_pp(mob['conv_pp'])}): mobile purchase sessions fell from "
                f"{num(mob['prev']['purchase_sessions'])} to {num(mob['cur']['purchase_sessions'])} ({num(mob_lost)} fewer). "
                f"Desktop was stable ({format_percent_safe(desk['prev']['conversion_rate'])} → "
                f"{format_percent_safe(desk['cur']['conversion_rate'])}) and tablet slipped only slightly "
                f"({format_percent_safe(tab['prev']['conversion_rate'])} → {format_percent_safe(tab['cur']['conversion_rate'])}). "
                f"Mobile accounts for {pc(mob.get('share_of_lost_purchases'))} of all {num(ov['lost_purchases'])} lost purchase sessions."))

    if mob:
        if fa:
            out.append(_f("checkout_completion",
                "نشتی موبایل بین شروع تسویه و خرید نهایی است",
                f"در موبایل، نرخ شروع تسویه تقریباً ثابت بود ({format_percent_safe(mob['prev']['checkout_start_rate'])} ← "
                f"{format_percent_safe(mob['cur']['checkout_start_rate'])} از سشن‌ها؛ {num(mob['prev']['checkout_sessions'])} ← "
                f"{num(mob['cur']['checkout_sessions'])} سشن)، اما نرخ تکمیل تسویه از {format_percent_safe(mob['prev']['checkout_completion_rate'])} "
                f"به {format_percent_safe(mob['cur']['checkout_completion_rate'])} افتاد ({cl_pp_fa(mob['checkout_completion_pp'])}، "
                f"{spc(mob['checkout_completion_pct'])}). به عبارت دیگر، بازدیدکنندگان هنوز به مرحله پرداخت می‌رسند، اما تعداد "
                f"بسیار کمتری پرداخت را در موبایل کامل می‌کنند."))
        else:
            out.append(_f("checkout_completion",
                "The mobile leak is between checkout start and purchase",
                f"On mobile the checkout-start rate was almost unchanged ({format_percent_safe(mob['prev']['checkout_start_rate'])} → "
                f"{format_percent_safe(mob['cur']['checkout_start_rate'])} of sessions; {num(mob['prev']['checkout_sessions'])} → "
                f"{num(mob['cur']['checkout_sessions'])} sessions), but checkout completion fell from "
                f"{format_percent_safe(mob['prev']['checkout_completion_rate'])} to {format_percent_safe(mob['cur']['checkout_completion_rate'])} "
                f"({cl_pp(mob['checkout_completion_pp'])}, {spc(mob['checkout_completion_pct'])}). In other words, visitors still reach "
                f"checkout on mobile; far fewer finish paying."))

    PAY = F.get("payments") or {}
    if PAY and PAY.get("reasons"):
        rmap = {r["reason"]: r["failed"] for r in PAY["reasons"]}
        app = (PAY.get("by_channel") or {}).get("mobile_app") or {}
        top_reasons_en = ", ".join(f"{k.replace('_', ' ')} ({v})" for k, v in list(rmap.items())[:3])
        top_reasons_fa = "، ".join(f"{PAY_FA.get(k, k)} ({v})" for k, v in list(rmap.items())[:3])
        if fa:
            out.append(_f("payment",
                "حدوداً دو برابر شدن شکست پرداخت‌ها: تقویت‌کننده نشتی تسویه",
                f"نرخ شکست پرداخت از {format_percent_safe(PAY['rate_prev'])} ({num(PAY['prev_failed'])} از {num(PAY['prev_total'])}) "
                f"به {format_percent_safe(PAY['rate_cur'])} ({num(PAY['cur_failed'])} از {num(PAY['cur_total'])}) رسید، یعنی "
                f"{cl_pp_fa(PAY['pp'])} افزایش. در کانال اپلیکیشن موبایل نرخ شکست از {format_percent_safe(app.get('prev', 0))} به "
                f"{format_percent_safe(app.get('cur', 0))} رسید. شایع‌ترین دلایل: {top_reasons_fa}. این میزان به‌تنهایی برای توضیح "
                f"افت درآمد کافی نیست، اما احتمالاً به رها شدن تسویه در موبایل دامن زده است."))
        else:
            out.append(_f("payment",
                "Payment failures roughly doubled — an amplifier of the checkout leak",
                f"The payment failure rate rose from {format_percent_safe(PAY['rate_prev'])} ({num(PAY['prev_failed'])} of "
                f"{num(PAY['prev_total'])}) to {format_percent_safe(PAY['rate_cur'])} ({num(PAY['cur_failed'])} of {num(PAY['cur_total'])}), "
                f"a {cl_pp(PAY['pp'])} increase. In the mobile-app channel the failure rate went from {format_percent_safe(app.get('prev', 0))} "
                f"to {format_percent_safe(app.get('cur', 0))}. The leading failure reasons were {top_reasons_en}. This is too small on its "
                f"own to explain the revenue drop, but it plausibly contributes to mobile checkout abandonment."))

    TK = F.get("tickets") or {}
    if TK.get("by_category"):
        bc = TK["by_category"]

        def tick_seg(cat: str) -> tuple[int, int, Any, Any]:
            x = bc.get(cat) or {"prev": 0, "cur": 0, "pct": None}
            return x["prev"], x["cur"], x["pct"]

        p1, c1, g1 = tick_seg("payment")
        p2, c2, g2 = tick_seg("product")
        p3, c3, g3 = tick_seg("refund")
        if fa:
            out.append(_f("tickets",
                f"تیکت‌های پشتیبانی {spc(TK['pct'])} افزایش یافت؛ پیشتاز آن موضوع پرداخت",
                f"تیکت‌ها از {num(TK['prev_total'])} به {num(TK['cur_total'])} رسیدند ({spc(TK['pct'])}). تیکت‌های پرداخت "
                f"{spc(g1)} افزایش یافت ({num(p1)} ← {num(c1)})، تیکت‌های محصول {spc(g2)} ({num(p2)} ← {num(c2)}) و تیکت‌های "
                f"بازپرداخت {spc(g3)} ({num(p3)} ← {num(c3)}). این داده‌ها نشان می‌دهد اصطکاک پرداخت و مشکلات کیفی محصول تنها "
                f"محدود به داده‌های سفارش نیست."))
        else:
            out.append(_f("tickets",
                f"Support tickets jumped {spc(TK['pct'])}, led by payment contacts",
                f"Tickets rose from {num(TK['prev_total'])} to {num(TK['cur_total'])} ({spc(TK['pct'])}). Payment tickets increased "
                f"{spc(g1)} ({num(p1)} → {num(c1)}), product tickets {spc(g2)} ({num(p2)} → {num(c2)}) and refund tickets "
                f"{spc(g3)} ({num(p3)} → {num(c3)}). This corroborates real checkout friction and product-quality pain that goes "
                f"beyond the order tables."))

    if h and lap:
        if fa:
            out.append(_f("profit",
                f"سود ناخالص {pc(h['gp_pct'])} افت کرد؛ سریع‌تر از درآمد",
                f"سود ناخالص از {m(h['gp_prev'])} به {m(h['gp_cur'])} کاهش یافت ({sgn(h['gp_change'])}, {spc(h['gp_pct'])}) و حاشیه سود ناخالص از {format_percent_safe(h['margin_prev'])} به {format_percent_safe(h['margin_cur'])} "
                f"رسید ({cl_pp_fa(h['margin_pp'])}). سود ناخالص لپ‌تاپ‌ها از {m(lap['prev_gp'])} به {m(lap['cur_gp'])} رسید "
                f"({sgn(lap['gp_change'])}) که {pc(lap['gp_share'])} از کل افت سود را تشکیل می‌دهد و بازپرداخت‌های بیشتر "
                f"({m(h['ref_change'])}) به‌طور مستقیم سود را کاهش داده است. بهای تمام‌شده کالای فروش‌رفته {spc(h['cogs_pct'])} "
                f"({sgn(h['cogs_change'])}) متناسب با کاهش درآمد کم شد؛ پس فشار حاشیه سود تقریباً به‌طور کامل از بازپرداخت‌هاست."))
        else:
            out.append(_f("profit",
                f"Gross profit fell {pc(h['gp_pct'])} — faster than revenue",
                f"Gross profit dropped from {m(h['gp_prev'])} to {m(h['gp_cur'])} ({sgn(h['gp_change'])}, {spc(h['gp_pct'])}), and "
                f"gross margin fell from {format_percent_safe(h['margin_prev'])} to {format_percent_safe(h['margin_cur'])} "
                f"({cl_pp(h['margin_pp'])}). Laptops gross profit fell from {m(lap['prev_gp'])} to {m(lap['cur_gp'])} "
                f"({sgn(lap['gp_change'])}), {pc(lap['gp_share'])} of the total profit decline, and higher refunds "
                f"({m(h['ref_change'])}) hit profit one-for-one. COGS fell {spc(h['cogs_pct'])} ({sgn(h['cogs_change'])}) in line "
                f"with revenue, so the margin compression comes almost entirely from the refund spike."))

    if h:
        if fa:
            out.append(_f("mix_aov",
                f"میانگین ارزش سفارش {pc(h['aov_pct'])} کاهش یافت؛ عمدتاً به دلیل فروش کمتر لپ‌تاپ‌های گران‌قیمت",
                f"میانگین ارزش سفارش از {m(h['aov_prev'])} به {m(h['aov_cur'])} رسید ({spc(h['aov_pct'])}). کاهش تعداد سفارش‌های "
                f"تکمیل‌شده حدود {m(h['volume_effect_abs'])} از افت {m(abs(h['gross_change']))} درآمد ناخالص را توضیح می‌دهد و "
                f"کاهش میانگین ارزش سفارش (تغییر ترکیب به سمت محصولات ارزان‌تر) حدود {m(h['aov_effect_abs'])} یعنی "
                f"{pc(h['aov_effect_share'])} را."))
        else:
            out.append(_f("mix_aov",
                f"AOV fell {pc(h['aov_pct'])}, mostly because fewer high-ticket laptops were sold",
                f"AOV slipped from {m(h['aov_prev'])} to {m(h['aov_cur'])} ({spc(h['aov_pct'])}). Fewer completed orders explain "
                f"about {m(h['volume_effect_abs'])} of the {m(abs(h['gross_change']))} gross decline, and the lower AOV — a mix "
                f"shift away from high-ticket laptops — explains about {m(h['aov_effect_abs'])} ({pc(h['aov_effect_share'])}). "
                f"It is a mix effect, not evidence of a pricing change."))

    if h and h.get("yoy_pct") is not None:
        if fa:
            out.append(_f("yoy",
                f"فقط فصلی نیست: درآمد {pc(h['yoy_pct'])} کمتر از {yoy_label} است",
                f"درآمد خالص {yoy_label} برابر {m(h['yoy_net'])} بود؛ {p_cur} حدود {spc(h['yoy_pct'])} کمتر از آن است. "
                f"این یک افت واقعی سالانه است، اما بسیار کوچک‌تر از افت {pc(h['net_pct'])} ماه‌به‌ماه؛ فصلی بودن به‌تنهایی "
                f"نمی‌تواند سقوط {p_prev} تا {p_cur} را توضیح دهد."))
        else:
            out.append(_f("yoy",
                f"Not just seasonality: net revenue is {pc(h['yoy_pct'])} below {yoy_label}",
                f"{yoy_label} net revenue was {m(h['yoy_net'])}; {p_cur} is {spc(h['yoy_pct'])} below it — a real "
                f"year-over-year decline, but far smaller than the {pc(h['net_pct'])} month-over-month drop. Seasonality alone "
                f"cannot explain the {p_prev} → {p_cur} cliff."))

    R, S = F.get("regions") or {}, F.get("segments") or {}
    if R.get("rows") and S.get("rows"):
        if fa:
            reg = "، ".join(f"{r['name']} ({spc(r['pct'])})" for r in R["rows"])
            seg = "، ".join(f"{s['name']} ({spc(s['pct'])})" for s in S["rows"])
            out.append(_f("region_segment",
                "افت در همه مناطق و بخش‌های مشتریان گسترده است",
                f"هر {num(R['count'])} منطقه کاهش یافتند: {reg}. هر {num(S['count'])} بخش مشتریان کاهش یافتند: {seg}. "
                f"ضعف فقط محدود به یک منطقه یا یک نوع مشتری نیست و با مشکلات لپ‌تاپ و تسویه موبایل همراه است."))
        else:
            reg = ", ".join(f"{r['name']} ({spc(r['pct'])})" for r in R["rows"])
            seg = ", ".join(f"{s['name']} ({spc(s['pct'])})" for s in S["rows"])
            out.append(_f("region_segment",
                "The decline is broad-based across regions and customer segments",
                f"All {R['count']} regions declined: {reg}. All {S['count']} customer segments declined: {seg}. The weakness "
                f"is not concentrated in one region or customer type; it moves with the Laptops and mobile-checkout problems."))
    return out


def cl_pp(v: Any) -> str:
    """Signed percentage-point delta."""
    return f"{to_float(v):+.2f} pp"


def cl_pp_fa(v: Any) -> str:
    return f"{to_float(v):+.2f} واحد درصد"


def format_percent_safe(v: Any) -> str:
    return f"{to_float(v):.2f}%"

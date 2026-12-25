"""Hypotheses (supported / partially supported / rejected) built from investigation facts."""
from __future__ import annotations

from typing import Any

from app.agents.findings import m, num, pc, sgn, spc, format_percent_safe, cl_pp, cl_pp_fa

RELEVANT: dict[str, set[str]] = {
    "laptop_category_collapse": {"revenue_drop", "general", "category", "profit"},
    "laptop_cancellations_out_of_stock": {"revenue_drop", "general", "category", "cancellations"},
    "laptop_refunds_quality": {"revenue_drop", "general", "category", "refunds", "product_refunds", "profit"},
    "novabook_pro_14_quality": {"revenue_drop", "general", "category", "refunds", "product_refunds"},
    "mobile_checkout_leak": {"revenue_drop", "general", "conversion", "category", "traffic"},
    "payment_failure_amplifier": {"revenue_drop", "general", "conversion", "cancellations", "traffic"},
    "traffic_decline": {"revenue_drop", "general", "conversion", "traffic"},
    "seasonality": {"revenue_drop", "general", "profit"},
    "aov_pricing": {"revenue_drop", "general", "profit", "category"},
    "regional_or_segment_shock": {"revenue_drop", "general"},
}


def _h(key: str, label: str, status: str, confidence: int, evidence: str) -> dict[str, Any]:
    return {"key": key, "label": label, "status": status, "confidence": confidence, "evidence": evidence}


def build_hypotheses(lang: str, F: dict[str, Any], focus: str) -> list[dict[str, Any]]:
    fa = lang == "fa"
    h = F.get("headline") or {}
    out: list[dict[str, Any]] = []
    allowed = RELEVANT

    def add(key: str, label_en: str, label_fa: str, status: str, confidence: int, ev_en: str, ev_fa: str) -> None:
        if focus in allowed.get(key, set()) and (ev_en or ev_fa):
            out.append(_h(key, label_fa if fa else label_en, status, confidence, ev_fa if fa else ev_en))

    lap = F.get("laptops")
    if lap and h:
        add("laptop_category_collapse", "Laptop category collapse", "ریزش دسته لپ‌تاپ", "supported", 96,
            f"Laptops net revenue fell {pc(lap['pct'])} ({m(lap['change'])}), {pc(lap['share_of_change'])} of the total {m(abs(h['net_change']))} decline.",
            f"درآمد خالص لپ‌تاپ‌ها {pc(lap['pct'])} ({m(lap['change'])}) کم شد؛ {pc(lap['share_of_change'])} از کل افت {m(abs(h['net_change']))}.")

    C = F.get("cancellations") or {}
    cl, ca, tlr = C.get("laptop"), C.get("overall"), C.get("top_laptop_reason")
    if cl and ca and tlr:
        add("laptop_cancellations_out_of_stock", "Laptop orders cancelled because of out-of-stock", "لغو سفارش‌های لپ‌تاپ به‌دلیل ناموجودی کالا", "supported", 92,
            f"Laptop order cancellation rate rose from {format_percent_safe(cl['rate_prev'])} to {format_percent_safe(cl['rate_cur'])} ({num(cl['cancelled_cur'])} cancelled orders); out_of_stock is the top reason ({num(tlr['laptop'])} of {num(cl['cancelled_cur'])}).",
            f"نرخ لغو سفارش‌های لپ‌تاپ از {format_percent_safe(cl['rate_prev'])} به {format_percent_safe(cl['rate_cur'])} رسید ({num(cl['cancelled_cur'])} سفارش)؛ ناموجودی کالا شایع‌ترین دلیل است ({num(tlr['laptop'])} از {num(cl['cancelled_cur'])}).")

    RF = F.get("refunds") or {}
    rlap, tp, q = RF.get("laptop"), RF.get("top_product"), RF.get("quality")
    if rlap and q and h:
        add("laptop_refunds_quality", "Laptop refunds driven by quality/condition issues", "بازپرداخت لپ‌تاپ‌ها ناشی از مشکلات کیفی/وضعیت کالا", "supported", 93,
            f"Laptop refunds went from {m(rlap['prev'])} to {m(rlap['cur'])} ({pc(rlap['share_of_cur_refunds'])} of June refunds). Quality/condition reasons account for {num(q['count'])} of {num(rlap['cur_count'])} laptop refunds and {pc(q['share_of_amount'])} of their value.",
            f"بازپرداخت لپ‌تاپ‌ها از {m(rlap['prev'])} به {m(rlap['cur'])} رسید ({pc(rlap['share_of_cur_refunds'])} از بازپرداخت‌های ژوئن). دلایل کیفی/وضعیت کالا {num(q['count'])} از {num(rlap['cur_count'])} بازپرداخت و {pc(q['share_of_amount'])} از مبلغ را تشکیل می‌دهد.")
    if tp and RF.get("top_product_quality_share") is not None:
        add("novabook_pro_14_quality", "NovaBook Pro 14 quality problem", "مشکل کیفی NovaBook Pro 14", "supported", 88,
            f"{tp['name']} is the top refunded product: {num(tp['count'])} refunds worth {m(tp['amount'])}, {pc(RF['top_product_quality_share'])} for damaged/quality/not-as-described reasons.",
            f"{tp['name']} پربازپرداخت‌ترین محصول است: {num(tp['count'])} بازپرداخت به ارزش {m(tp['amount'])} که {pc(RF['top_product_quality_share'])} آن به دلایل آسیب/کیفیت/مغایرت با توضیحات است.")

    D = F.get("devices") or {}
    mob, ov = D.get("mobile"), D.get("overall")
    if mob and ov:
        add("mobile_checkout_leak", "Mobile checkout-completion leak", "نشتی تکمیل تسویه در موبایل", "supported", 90,
            f"Mobile conversion fell {pc(mob['conv_pct'])} ({format_percent_safe(mob['prev']['conversion_rate'])} → {format_percent_safe(mob['cur']['conversion_rate'])}). Checkout-start rate barely moved ({format_percent_safe(mob['prev']['checkout_start_rate'])} → {format_percent_safe(mob['cur']['checkout_start_rate'])}), while checkout completion dropped from {format_percent_safe(mob['prev']['checkout_completion_rate'])} to {format_percent_safe(mob['cur']['checkout_completion_rate'])} ({cl_pp(mob['checkout_completion_pp'])}).",
            f"نرخ تبدیل موبایل {pc(mob['conv_pct'])} افت کرد ({format_percent_safe(mob['prev']['conversion_rate'])} ← {format_percent_safe(mob['cur']['conversion_rate'])}). نرخ شروع تسویه تقریباً ثابت ماند ({format_percent_safe(mob['prev']['checkout_start_rate'])} ← {format_percent_safe(mob['cur']['checkout_start_rate'])}) اما تکمیل تسویه از {format_percent_safe(mob['prev']['checkout_completion_rate'])} به {format_percent_safe(mob['cur']['checkout_completion_rate'])} افتاد ({cl_pp_fa(mob['checkout_completion_pp'])}).")

    PAY = F.get("payments") or {}
    TK = F.get("tickets") or {}
    ptk = (TK.get("by_category") or {}).get("payment") or {}
    if PAY and PAY.get("reasons_total") and ptk:
        add("payment_failure_amplifier", "Payment failures amplified the checkout drop", "شکست پرداخت‌ها نشتی تسویه را تشدید کرد", "partially_supported", 55,
            f"Payment failure rate rose from {format_percent_safe(PAY['rate_prev'])} to {format_percent_safe(PAY['rate_cur'])} ({num(PAY['cur_failed'])} of {num(PAY['cur_total'])} payments) and payment tickets jumped from {num(ptk['prev'])} to {num(ptk['cur'])}. Real, but too small to be the primary driver.",
            f"نرخ شکست پرداخت از {format_percent_safe(PAY['rate_prev'])} به {format_percent_safe(PAY['rate_cur'])} رسید ({num(PAY['cur_failed'])} از {num(PAY['cur_total'])} پرداخت) و تیکت‌های پرداخت از {num(ptk['prev'])} به {num(ptk['cur'])} جهش کرد. واقعی است، اما برای محرک اصلی بودن بسیار کوچک است.")

    if ov and h:
        add("traffic_decline", "Lower traffic caused the revenue drop", "کاهش ترافیک علت افت درآمد بود", "not_supported", 8,
            f"Sessions fell only {spc(ov['sessions_pct'])} ({num(ov['prev']['sessions'])} → {num(ov['cur']['sessions'])}), far too little to explain a {spc(h['net_pct'])} revenue change.",
            f"سشن‌ها فقط {spc(ov['sessions_pct'])} کم شدند ({num(ov['prev']['sessions'])} ← {num(ov['cur']['sessions'])})؛ این مقدار برای توضیح تغییر {spc(h['net_pct'])} درآمد بسیار ناچیز است.")

    if h and h.get("yoy_pct") is not None:
        add("seasonality", "Seasonality / seasonal slowdown", "فصلی بودن / کندی فصلی", "not_supported", 15,
            f"Net revenue is {spc(h['yoy_pct'])} vs {F['yoy']['label']} ({m(h['yoy_net'])}); the {spc(h['net_pct'])} month-over-month drop is much larger than the year-over-year gap.",
            f"درآمد خالص نسبت به {F['yoy']['label']} ({m(h['yoy_net'])}) برابر {spc(h['yoy_pct'])} است؛ افت {spc(h['net_pct'])} ماه‌به‌ماه بسیار بزرگ‌تر از فاصله سالانه است.")

    if h and lap:
        add("aov_pricing", "Lower prices / AOV drove the decline", "کاهش قیمت‌ها یا میانگین ارزش سفارش محرک اصلی بود", "partially_supported", 40,
            f"AOV fell {pc(h['aov_pct'])} ({m(h['aov_prev'])} → {m(h['aov_cur'])}), explaining about {m(h['aov_effect_abs'])} ({pc(h['aov_effect_share'])}) of the gross decline. It is a secondary mix effect (fewer laptops), not the main driver; fewer orders explain {m(h['volume_effect_abs'])}.",
            f"میانگین ارزش سفارش {pc(h['aov_pct'])} افت کرد ({m(h['aov_prev'])} ← {m(h['aov_cur'])}) و حدود {m(h['aov_effect_abs'])} ({pc(h['aov_effect_share'])}) از افت درآمد ناخالص را توضیح می‌دهد. این یک اثر ترکیبی ثانویه (لپ‌تاپ کمتر) است، نه محرک اصلی؛ کاهش تعداد سفارش‌ها {m(h['volume_effect_abs'])} را توضیح می‌دهد.")

    R, S = F.get("regions") or {}, F.get("segments") or {}
    if R.get("declined_count") == R.get("count") and S.get("declined_count") == S.get("count") and R.get("count"):
        add("regional_or_segment_shock", "A single region or customer segment shock", "شوک در یک منطقه یا بخش خاص مشتریان", "not_supported", 5,
            f"All {R['count']} regions and all {S['count']} customer segments declined; the weakness is broad-based.",
            f"هر {R['count']} منطقه و هر {S['count']} بخش مشتریان کاهش یافتند؛ ضعف گسترده است.")
    return out

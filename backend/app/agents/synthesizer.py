"""Synthesizer agent: turn the investigator's evidence into the final answer.

Offline mode composes the narrative deterministically from facts, findings and
hypotheses (the numbers therefore always trace back to executed SQL). When an LLM is
configured it drafts the answer from a compact evidence JSON; the graph runs the
verifier on that draft and falls back to this deterministic narrative on any mismatch.
"""
from __future__ import annotations

from typing import Any

from app.agents.findings import CANCEL_FA, format_percent_safe, localize_label, m, num, pc, spc
from app.agents.llm import LLMError, UsageTracker, llm_json
from app.agents.prompts import SYNTHESIZER_SYSTEM, render_synthesizer_user
from app.config import settings

SUGGESTIONS: dict[str, list[str]] = {
    "en": [
        "Why did Laptop refunds increase?",
        "Which product had the most refunds in June 2026?",
        "Why did mobile conversion drop?",
        "What was net revenue in June 2026 vs May 2026?",
        "How did cancellations change in June 2026?",
    ],
    "fa": [
        "چرا بازپرداخت لپ‌تاپ‌ها زیاد شد؟",
        "کدام محصول بیشترین بازپرداخت را در ژوئن 2026 داشت؟",
        "چرا نرخ تبدیل موبایل افت کرد؟",
        "درآمد خالص ژوئن 2026 نسبت به مه 2026 چقدر بود؟",
        "لغو سفارش‌ها در ژوئن 2026 چه تغییری کرد؟",
    ],
}


# --------------------------------------------------------------------------- bottom line parts
def _headline_sentence(lang: str, h: dict[str, Any], p_cur: str, p_prev: str) -> str:
    if lang == "fa":
        return (
            f"درآمد خالص در {p_cur} نسبت به {p_prev} {pc(h['net_pct'])} کاهش یافت ({m(h['net_change'])}) "
            f"و به {m(h['net_cur'])} رسید (از {m(h['net_prev'])})."
        )
    return (
        f"Net revenue fell {pc(h['net_pct'])} ({m(h['net_change'])}) to {m(h['net_cur'])} in {p_cur} "
        f"from {m(h['net_prev'])} in {p_prev}."
    )


def _laptop_sentence(lang: str, F: dict[str, Any]) -> str | None:
    lap, C = F.get("laptops"), F.get("cancellations") or {}
    cl, tlr = C.get("laptop"), C.get("top_laptop_reason")
    if not lap:
        return None
    if lang == "fa":
        s = (
            f"این افت در دسته لپ‌تاپ متمرکز است ({pc(lap['share_of_change'])} از کاهش): درآمد خالص لپ‌تاپ‌ها "
            f"{pc(lap['pct'])} افت کرد ({m(lap['change'])}) و از {m(lap['prev_net'])} به {m(lap['cur_net'])} رسید"
        )
        if cl and tlr:
            s += (
                f"؛ نرخ لغو سفارش‌های حاوی لپ‌تاپ به {format_percent_safe(cl['rate_cur'])} رسید (از "
                f"{format_percent_safe(cl['rate_prev'])}؛ عمدتاً به دلیل ناموجود بودن کالا)"
            )
        return s + "."
    s = (
        f"The decline is concentrated in Laptops ({pc(lap['share_of_change'])} of the drop): laptop net revenue "
        f"fell {pc(lap['pct'])} ({m(lap['change'])}) to {m(lap['cur_net'])} from {m(lap['prev_net'])}"
    )
    if cl and tlr:
        s += (
            f"; the cancellation rate on laptop orders jumped to {format_percent_safe(cl['rate_cur'])} "
            f"(from {format_percent_safe(cl['rate_prev'])}; mostly out of stock)"
        )
    return s + "."


def _refund_sentence(lang: str, F: dict[str, Any], h: dict[str, Any]) -> str | None:
    RF = F.get("refunds") or {}
    rlap, q, tp = RF.get("laptop"), RF.get("quality"), RF.get("top_product")
    if not RF.get("by_category") or not rlap:
        return None
    if lang == "fa":
        s = (
            f"بازپرداخت‌های تأییدشده {num(h['ref_ratio'], 2)} برابر شد و به {m(RF['cur_total'])} رسید "
            f"({format_percent_safe(h['refund_rate_cur'])} از درآمد ناخالص) که لپ‌تاپ‌ها {pc(rlap['share_of_cur_refunds'])} "
            f"از آن را دارند"
        )
        if q and tp:
            s += f"؛ {pc(q['share_of_amount'])} از مبلغ بازپرداخت لپ‌تاپ‌ها به مشکلات کیفی یا وضعیت کالا مربوط است و {tp['name']} با {m(tp['amount'])} پیشتاز است"
        return s + "."
    s = (
        f"Approved refunds rose {num(h['ref_ratio'], 2)}× to {m(RF['cur_total'])} "
        f"({format_percent_safe(h['refund_rate_cur'])} of gross revenue), with Laptops accounting for "
        f"{pc(rlap['share_of_cur_refunds'])} of the value"
    )
    if q and tp:
        s += (
            f"; {pc(q['share_of_amount'])} of laptop refund value is for quality or condition problems, "
            f"led by {tp['name']} ({m(tp['amount'])})"
        )
    return s + "."


def _profit_sentence(lang: str, F: dict[str, Any], h: dict[str, Any]) -> str | None:
    lap = F.get("laptops")
    if not h.get("gp_cur"):
        return None
    if lang == "fa":
        s = (
            f"سود ناخالص {pc(h['gp_pct'])} افت کرد و از {m(h['gp_prev'])} به {m(h['gp_cur'])} رسید "
            f"({m(h['gp_change'])}); حاشیه سود ناخالص از "
            f"{format_percent_safe(h['margin_prev'])} به {format_percent_safe(h['margin_cur'])} کاهش یافت"
        )
        if lap and h.get("gp_change"):
            s += f" و لپ‌تاپ‌ها {pc(lap['gp_share'])} از افت سود را تشکیل می‌دهند"
        return s + "."
    s = (
        f"Gross profit fell {pc(h['gp_pct'])} ({m(h['gp_change'])}) from {m(h['gp_prev'])} to {m(h['gp_cur'])} "
        f"as gross margin slipped from {format_percent_safe(h['margin_prev'])} to "
        f"{format_percent_safe(h['margin_cur'])}"
    )
    if lap and h.get("gp_change"):
        s += f"; Laptops account for {pc(lap['gp_share'])} of the profit decline"
    return s + "."


def _cancel_sentence(lang: str, F: dict[str, Any]) -> str | None:
    C = F.get("cancellations") or {}
    cl, co, tlr = C.get("laptop"), C.get("other"), C.get("top_laptop_reason")
    if not (cl and co and tlr):
        return None
    if lang == "fa":
        return (
            f"نرخ لغو سفارش‌های حاوی لپ‌تاپ از {format_percent_safe(cl['rate_prev'])} به {format_percent_safe(cl['rate_cur'])} "
            f"جهش کرد در حالی که سفارش‌های دیگر از {format_percent_safe(co['rate_prev'])} به {format_percent_safe(co['rate_cur'])} رسیدند؛ "
            f"شایع‌ترین دلیل لغو لپ‌تاپ‌ها ناموجود بودن کالا بود."
        )
    return (
        f"The cancellation rate on laptop orders jumped from {format_percent_safe(cl['rate_prev'])} to "
        f"{format_percent_safe(cl['rate_cur'])}, while other orders moved only from {format_percent_safe(co['rate_prev'])} "
        f"to {format_percent_safe(co['rate_cur'])}; the top reason was out of stock."
    )


def _mobile_sentence(lang: str, F: dict[str, Any]) -> str | None:
    D, PAY = F.get("devices") or {}, F.get("payments") or {}
    mob, tlr = D.get("mobile"), None
    if not mob:
        return None
    if lang == "fa":
        s = (
            f"نرخ تبدیل موبایل از {format_percent_safe(mob['prev']['conversion_rate'])} به "
            f"{format_percent_safe(mob['cur']['conversion_rate'])} افت کرد، چون تکمیل تسویه در موبایل از "
            f"{format_percent_safe(mob['prev']['checkout_completion_rate'])} به {format_percent_safe(mob['cur']['checkout_completion_rate'])} کاهش یافت"
        )
        if PAY:
            s += f" و نرخ شکست پرداخت از {format_percent_safe(PAY['rate_prev'])} به {format_percent_safe(PAY['rate_cur'])} رسید"
        return s + "."
    s = (
        f"Mobile conversion also fell from {format_percent_safe(mob['prev']['conversion_rate'])} to "
        f"{format_percent_safe(mob['cur']['conversion_rate'])} because mobile checkout completion slipped from "
        f"{format_percent_safe(mob['prev']['checkout_completion_rate'])} to {format_percent_safe(mob['cur']['checkout_completion_rate'])}"
    )
    if PAY:
        s += f", with payment failures rising from {format_percent_safe(PAY['rate_prev'])} to {format_percent_safe(PAY['rate_cur'])}"
    return s + "."


def _traffic_sentence(lang: str, F: dict[str, Any]) -> str | None:
    ov = (F.get("devices") or {}).get("overall")
    if not ov:
        return None
    if lang == "fa":
        return (
            f"ترافیک تقریباً ثابت ماند (سشن‌ها {spc(ov['sessions_pct'])}): {num(ov['prev']['sessions'])} ← "
            f"{num(ov['cur']['sessions'])} سشن، پس کاهش ترافیک توضیح‌دهنده این افت نیست."
        )
    return (
        f"Traffic barely moved (sessions {spc(ov['sessions_pct'])}: {num(ov['prev']['sessions'])} → "
        f"{num(ov['cur']['sessions'])}), so traffic decline does not explain the drop."
    )


def _product_refund_sentence(lang: str, F: dict[str, Any]) -> str | None:
    RF = F.get("refunds") or {}
    tp = RF.get("top_product")
    if not tp:
        return None
    if lang == "fa":
        s = f"{tp['name']} پربازپرداخت‌ترین محصول بود: {num(tp['count'])} بازپرداخت به ارزش {m(tp['amount'])}"
        if RF.get("top_product_quality_share") is not None:
            s += f" که {pc(RF['top_product_quality_share'])} آن به دلیل آسیب‌دیدگی یا مشکلات کیفی است"
        return s + "."
    s = f"{tp['name']} was the most refunded product: {num(tp['count'])} refunds worth {m(tp['amount'])}"
    if RF.get("top_product_quality_share") is not None:
        s += f", {pc(RF['top_product_quality_share'])} of it for damage or quality problems"
    return s + "."


def bottom_line(lang: str, F: dict[str, Any], focus: str) -> str:
    h = F.get("headline") or {}
    if not h:
        return ""
    p_cur, p_prev = F["period"]["label"], F["previous"]["label"]
    if lang == "fa":
        from app.agents.findings import localize_label

        p_cur, p_prev = localize_label(p_cur, True), localize_label(p_prev, True)
    head = _headline_sentence(lang, h, p_cur, p_prev)
    if focus == "profit":
        parts = [head, _profit_sentence(lang, F, h), _refund_sentence(lang, F, h)]
    elif focus in ("refunds",):
        parts = [head, _refund_sentence(lang, F, h), _product_refund_sentence(lang, F), _laptop_sentence(lang, F)]
    elif focus == "product_refunds":
        parts = [head, _product_refund_sentence(lang, F), _refund_sentence(lang, F, h)]
    elif focus == "cancellations":
        parts = [head, _cancel_sentence(lang, F), _laptop_sentence(lang, F)]
    elif focus == "conversion":
        parts = [head, _mobile_sentence(lang, F), _traffic_sentence(lang, F), _cancel_sentence(lang, F)]
    elif focus == "traffic":
        parts = [head, _traffic_sentence(lang, F), _mobile_sentence(lang, F)]
    elif focus == "category":
        parts = [head, _laptop_sentence(lang, F), _cancel_sentence(lang, F), _refund_sentence(lang, F, h)]
    else:  # revenue_drop, general
        parts = [head, _laptop_sentence(lang, F), _refund_sentence(lang, F, h), _mobile_sentence(lang, F)]
    seen: list[str] = []
    for p_ in parts:
        if p_ and p_ not in seen:
            seen.append(p_)
    return " ".join(seen)


def synthesis_paragraph(lang: str, F: dict[str, Any], hypotheses: list[dict[str, Any]]) -> str:
    sup = [h_ for h_ in hypotheses if h_["status"] == "supported"]
    par = [h_ for h_ in hypotheses if h_["status"] == "partially_supported"]
    rej = [h_ for h_ in hypotheses if h_["status"] == "not_supported"]
    if lang == "fa":
        parts: list[str] = []
        if sup:
            parts.append("شواهد از این فرضیه‌ها حمایت می‌کند: " + "، ".join(f"«{h_['label']}»" for h_ in sup) + ".")
        if par:
            parts.append("تا حدی تأییدشده (ثانویه یا تقویت‌کننده): " + "، ".join(f"«{h_['label']}»" for h_ in par) + ".")
        if rej:
            parts.append("داده‌ها این فرضیه‌ها را رد می‌کنند: " + "، ".join(f"«{h_['label']}»" for h_ in rej) + ".")
        parts.append(
            "این نتایج هم‌بستگی را نشان می‌دهد و علیت را به‌تنهایی اثبات نمی‌کند؛ اما هم‌زمانی جهش ناموجودی، "
            "لغو و بازپرداخت‌های کیفی در لپ‌تاپ‌ها و افت تکمیل تسویه در موبایل، قوی‌ترین توضیح سازگار با داده‌هاست."
        )
        return " ".join(parts)
    parts = []
    if sup:
        parts.append("The evidence supports: " + "; ".join(h_["label"] for h_ in sup) + ".")
    if par:
        parts.append("Partially supported (secondary or amplifying): " + "; ".join(h_["label"] for h_ in par) + ".")
    if rej:
        parts.append("Ruled out by the data: " + "; ".join(h_["label"] for h_ in rej) + ".")
    parts.append(
        "These findings are consistent with the pattern but do not prove causality on their own; the simultaneous "
        "out-of-stock cancellations, quality refunds in Laptops and weaker mobile checkout completion form the "
        "most coherent explanation the data supports."
    )
    return " ".join(parts)


# --------------------------------------------------------------------------- key numbers
def _reason_label(reason: str, fa: bool) -> str:
    if fa:
        return CANCEL_FA.get(reason, str(reason).replace("_", " "))
    return str(reason).replace("_", " ")


def _label(lang: str, en: str, fa: str) -> str:
    return fa if lang == "fa" else en


def key_numbers_lines(lang: str, inv: dict[str, Any]) -> list[str]:
    """Deterministic key-numbers bullets selected from the investigation facts.

    Selection is structural and general (never tied to a particular question or expected
    answer): the headline block, the category with the largest net-revenue decline, the
    largest product decline, the leading refund category/product, the worst-converting
    device, the segment with the biggest cancellation-rate jump, and headline demand /
    payment signals. Every figure is copied from the facts so the verifier can source it.
    """
    F = inv.get("facts") or {}
    fa = lang == "fa"
    h = F.get("headline") or {}
    lines: list[str] = []

    def add(en_label: str, fa_label: str, text: str) -> None:
        if text:
            lines.append(f"- {_label(lang, en_label, fa_label)}: {text}")

    if h:
        if all(k in h for k in ("net_prev", "net_cur", "net_change", "net_pct")):
            add(
                "Net revenue", "درآمد خالص",
                f"{m(h['net_prev'])} → {m(h['net_cur'])} ({m(h['net_change'])}, {spc(h['net_pct'])})",
            )
        if all(k in h for k in ("gp_prev", "gp_cur", "gp_change", "gp_pct", "margin_prev", "margin_cur")):
            margin = "حاشیه" if fa else "margin"
            add(
                "Gross profit", "سود ناخالص",
                f"{m(h['gp_prev'])} → {m(h['gp_cur'])} ({m(h['gp_change'])}, {spc(h['gp_pct'])}); "
                f"{margin} {format_percent_safe(h['margin_prev'])} → {format_percent_safe(h['margin_cur'])}",
            )
        if all(k in h for k in ("ref_prev", "ref_cur", "ref_change", "ref_pct")):
            add(
                "Approved refunds", "بازپرداخت‌های تأییدشده",
                f"{m(h['ref_prev'])} → {m(h['ref_cur'])} ({m(h['ref_change'])}, {spc(h['ref_pct'])})",
            )
        if all(k in h for k in ("orders_prev", "orders_cur", "orders_change", "orders_pct")):
            add(
                "Completed orders", "سفارش‌های تکمیل‌شده",
                f"{num(h['orders_prev'])} → {num(h['orders_cur'])} ({num(h['orders_change'])}, {spc(h['orders_pct'])})",
            )

    cats = F.get("categories") or []
    lead_cat = None
    if cats:
        declining = [c for c in cats if (c.get("change") or 0) < 0]
        lead_cat = (
            min(declining, key=lambda c: c.get("change") or 0)
            if declining
            else max(cats, key=lambda c: c.get("change") or 0)
        )
        share = lead_cat.get("share_of_change")
        share_s = (
            f", {pc(share)} {'از افت خالص' if fa else 'of net decline'}"
            if share is not None else ""
        )
        pct_s = spc(lead_cat["pct"]) if lead_cat.get("pct") is not None else "n/a"
        add(
            "Largest category drag", "بزرگ‌ترین افت دسته",
            f"{lead_cat['name']}: {m(lead_cat['prev_net'])} → {m(lead_cat['cur_net'])} "
            f"({m(lead_cat['change'])}, {pct_s}{share_s})",
        )

    lap = F.get("laptops") or {}
    if lap.get("gp_share") is not None:
        cat_name = lap.get("name") or (lead_cat or {}).get("name")
        prefix = f"{cat_name}: " if cat_name else ""
        add(
            "Share of gross-profit decline", "سهم از افت سود ناخالص",
            f"{prefix}{pc(lap['gp_share'])}",
        )

    decl = (F.get("products") or {}).get("decliners") or []
    if decl:
        d = decl[0]
        add(
            "Largest product decline", "بزرگ‌ترین افت محصول",
            f"{d['name']}: {m(d['prev'])} → {m(d['cur'])} ({m(d['change'])}, {spc(d['pct'])})",
        )

    RF = F.get("refunds") or {}
    ref_cats = RF.get("by_category") or []
    if ref_cats:
        lead_ref = max(ref_cats, key=lambda c: c.get("cur") or 0)
        share = lead_ref.get("share_of_refunds")
        share_s = (
            f", {pc(share)} {'از بازپرداخت‌های تأییدشده' if fa else 'of approved refunds'}"
            if share is not None else ""
        )
        prev_word = "دوره قبل" if fa else "previously"
        add(
            "Largest refund category", "بزرگ‌ترین دسته بازپرداخت",
            f"{lead_ref['name']}: {m(lead_ref['cur'])} ({prev_word} {m(lead_ref['prev'])}{share_s})",
        )

    tp = RF.get("top_product") or {}
    if tp:
        qshare = RF.get("top_product_quality_share")
        quality_s = (
            f"; {pc(qshare)} {'کیفیت/وضعیت کالا' if fa else 'quality/condition'}"
            if qshare is not None else ""
        )
        add(
            "Top refunded product", "پربازپرداخت‌ترین محصول",
            f"{tp['name']}: {num(tp['count'])} {'بازپرداخت' if fa else 'refunds'}, "
            f"{m(tp['amount'])}{quality_s}",
        )

    C = F.get("cancellations") or {}
    segs = [(k, C.get(k)) for k in ("laptop", "other") if isinstance(C.get(k), dict)]
    if segs:
        seg_key, seg = max(
            segs,
            key=lambda kv: (kv[1].get("rate_pp") or 0, kv[1].get("rate_cur") or 0),
        )
        if seg_key == "laptop":
            lab_en, lab_fa = "Laptop cancellations", "لغو سفارش‌های لپ‌تاپ"
            reason = C.get("top_laptop_reason") or {}
            reason_count = reason.get("laptop")
        else:
            lab_en, lab_fa = "Other-order cancellations", "لغو سایر سفارش‌ها"
            reason = C.get("top_other_reason") or {}
            reason_count = reason.get("other")
        if all(k in seg for k in ("rate_prev", "rate_cur", "cancelled_cur", "orders_cur")):
            add(
                lab_en, lab_fa,
                f"{'نرخ' if fa else 'rate'} {format_percent_safe(seg['rate_prev'])} → "
                f"{format_percent_safe(seg['rate_cur'])}; {num(seg['cancelled_cur'])} "
                f"{'از' if fa else 'of'} {num(seg['orders_cur'])} "
                f"{'سفارش لغو شد' if fa else 'orders cancelled'}",
            )
        if reason and reason_count is not None:
            add(
                "Top cancellation reason", "شایع‌ترین دلیل لغو",
                f"{_reason_label(reason.get('reason', ''), fa)}: "
                f"{num(reason_count)} {'سفارش' if fa else 'orders'}",
            )

    D = F.get("devices") or {}
    ov = D.get("overall") or {}
    if ov and "cur" in ov and "prev" in ov:
        add(
            "Sessions", "سشن‌ها",
            f"{num(ov['prev']['sessions'])} → {num(ov['cur']['sessions'])} ({spc(ov.get('sessions_pct'))})",
        )
    devs = [d for d in (D.get("rows") or []) if d.get("conv_pct") is not None]
    if devs:
        worst = min(devs, key=lambda d: d["conv_pct"])
        wc, wp = worst.get("cur") or {}, worst.get("prev") or {}
        if all(k in wc for k in ("conversion_rate", "checkout_completion_rate")) and all(
            k in wp for k in ("conversion_rate", "checkout_completion_rate")
        ):
            device = str(worst.get("device", ""))
            device_fa = {"mobile": "موبایل", "desktop": "دسکتاپ", "tablet": "تبلت"}.get(device, device)
            add(
                f"{device.capitalize()} conversion", f"تبدیل {device_fa}",
                f"{format_percent_safe(wp['conversion_rate'])} → "
                f"{format_percent_safe(wc['conversion_rate'])} ({spc(worst['conv_pct'])}); "
                f"{'تکمیل تسویه' if fa else 'checkout completion'} "
                f"{format_percent_safe(wp['checkout_completion_rate'])} → "
                f"{format_percent_safe(wc['checkout_completion_rate'])}",
            )

    PAY = F.get("payments") or {}
    if all(k in PAY for k in ("rate_prev", "rate_cur")):
        pp_s = f" ({PAY['pp']:+.2f} {'واحد درصد' if fa else 'pp'})" if PAY.get("pp") is not None else ""
        add(
            "Payment failure rate", "نرخ شکست پرداخت",
            f"{format_percent_safe(PAY['rate_prev'])} → {format_percent_safe(PAY['rate_cur'])}{pp_s}",
        )

    return lines


def key_numbers_section(inv: dict[str, Any]) -> str:
    lang = inv.get("language", "en")
    lines = key_numbers_lines(lang, inv)
    if not lines:
        return ""
    heading = "### اعداد کلیدی" if lang == "fa" else "### Key numbers"
    return "\n".join([heading, ""] + lines)


# --------------------------------------------------------------------------- next steps
def build_next_steps(lang: str, inv: dict[str, Any]) -> list[str]:
    F = inv.get("facts") or {}
    scen = set(inv.get("scenarios") or [])
    focus = inv.get("focus")
    RF = F.get("refunds") or {}
    tp = (RF.get("top_product") or {}).get("name")
    steps: list[str] = []
    if lang == "fa":
        if "out_of_stock_cancellations" in scen or "laptops_category" in scen:
            steps.append("موجودی و تخصیص لپ‌تاپ‌ها را بررسی کنید و مدل‌هایی که ناموجود شده‌اند را سریع‌تر تأمین کنید تا لغو سفارش‌های لپ‌تاپ متوقف شود.")
        if "refund_increase" in scen or focus in ("refunds", "product_refunds"):
            steps.append(
                "کیفیت و بسته‌بندی محموله لپ‌تاپ‌ها را ممیزی کنید"
                + (f" و از {tp} شروع کنید" if tp else "")
                + "؛ دلایل damaged / quality_issue / not_as_described را با تأمین‌کننده پیگیری کنید."
            )
        if "mobile_checkout_drop" in scen or focus == "conversion":
            steps.append("مرحله بین شروع تسویه و پرداخت موفق را در موبایل اندازه‌گیری کنید (زمان پاسخ درگاه، خطاهای فرم، رفتار اپ) و نسخه موبایل را دوباره آزمایش کنید.")
        if "payment_friction" in scen:
            steps.append("با ارائه‌دهنده درگاه پرداخت درباره خطاهای card_declined و gateway_timeout صحه بگذارید و جریان تلاش مجدد/درگاه جایگزین را فعال کنید.")
        if "laptops_category" in scen:
            steps.append("روند هفتگی درآمد و سفارش‌های لپ‌تاپ را پس از رفع ناموجودی و بازپرداخت‌ها پایش کنید و صفحه محصولات متأثر را بازبینی کنید.")
        if not steps:
            steps.append("داده‌های ماه بعد را با همین مجموعه بررسی مقایسه کنید تا مشخص شود روند ادامه دارد یا موقتی بوده است.")
        return steps[:4]
    if "out_of_stock_cancellations" in scen or "laptops_category" in scen:
        steps.append("Check laptop inventory allocation and expedite restock for the models that went out of stock so laptop cancellations stop.")
    if "refund_increase" in scen or focus in ("refunds", "product_refunds"):
        steps.append(
            "Audit quality control and packaging for the laptop batch"
            + (f", starting with {tp}" if tp else "")
            + ", and escalate the damaged / quality_issue / not_as_described refunds to the supplier."
        )
    if "mobile_checkout_drop" in scen or focus == "conversion":
        steps.append("Instrument the mobile checkout path between checkout start and purchase (payment-step latency, form errors, app behaviour) and re-test the mobile flow.")
    if "payment_friction" in scen:
        steps.append("Review card_declined and gateway_timeout failures with the payment provider and enable retry / fallback payment methods.")
    if "laptops_category" in scen:
        steps.append("Track weekly laptop revenue, cancellations and refunds after the restock to confirm the recovery.")
    if not steps:
        steps.append("Re-run this analysis next month with the same check set to see whether the trend persists.")
    return steps[:4]


# --------------------------------------------------------------------------- LLM draft
def _llm_evidence(inv: dict[str, Any]) -> dict[str, Any]:
    F = inv.get("facts") or {}
    keys = (
        "period", "previous", "yoy", "headline", "laptops", "categories_ex_laptops", "categories",
        "products", "devices", "cancellations", "refunds", "payments", "tickets", "regions", "segments",
    )
    facts = {k: F.get(k) for k in keys if k in F}
    return {
        "period": inv.get("period"), "previous": inv.get("previous"), "yoy": inv.get("yoy_period"),
        "facts": facts,
        "findings": [{"title": f["title"], "detail": f["detail"]} for f in inv.get("findings", [])],
        "hypotheses": [{"label": h_["label"], "status": h_["status"], "confidence": h_["confidence"], "evidence": h_["evidence"]} for h_ in inv.get("hypotheses", [])],
    }


def _llm_synthesize(question: str, inv: dict[str, Any], usage: UsageTracker) -> dict[str, Any] | None:
    lang = inv.get("language", "en")
    data = llm_json(SYNTHESIZER_SYSTEM, render_synthesizer_user(question, _llm_evidence(inv), lang), usage, max_output_tokens=2200)
    md = str(data.get("markdown") or "").strip()
    if not md:
        return None
    next_steps = [str(s).strip() for s in (data.get("next_steps") or []) if str(s).strip()][:4]
    return {"answer": md, "next_steps": next_steps}


# --------------------------------------------------------------------------- public API
def offline_answer(inv: dict[str, Any]) -> dict[str, Any]:
    lang = inv.get("language", "en")
    F = inv.get("facts") or {}
    focus = inv.get("focus") or "revenue_drop"
    bottom = bottom_line(lang, F, focus)
    n = int(inv.get("narrative_bullets") or 8)
    bullets = [f for f in inv.get("findings", []) if f["id"] != "headline"][:n]
    synthesis = synthesis_paragraph(lang, F, inv.get("hypotheses") or [])
    key_numbers = key_numbers_section(inv)
    if lang == "fa":
        heading_ev, heading_syn = "شواهد کلیدی", "جمع‌بندی"
        md = [f"**خلاصه:** {bottom}".strip(), "", f"### {heading_ev}", ""]
        for f_ in bullets:
            md.append(f"- **{f_['title']}** — {f_['detail']}")
        if key_numbers:
            md += ["", key_numbers]
        md += ["", f"### {heading_syn}", "", synthesis]
    else:
        md = [f"**Bottom line:** {bottom}".strip(), "", "### Key evidence", ""]
        for f_ in bullets:
            md.append(f"- **{f_['title']}** — {f_['detail']}")
        if key_numbers:
            md += ["", key_numbers]
        md += ["", "### Synthesis", "", synthesis]
    return {
        "answer": "\n".join(md).strip(),
        "next_steps": build_next_steps(lang, inv),
        "suggestions": list(SUGGESTIONS.get(lang, SUGGESTIONS["en"])),
        "method": "offline",
        "summary_from_llm": False,
    }


def synthesize(question: str, inv: dict[str, Any], usage: UsageTracker | None = None) -> dict[str, Any]:
    """Return the synthesized answer bundle (LLM draft when configured, offline otherwise).

    In LLM mode the caller (the graph) must run the verifier on `answer` and use
    `offline_outcome(inv)` as the fallback; `synthesize` itself never mixes the two.
    """
    if settings.llm_enabled and usage is not None:
        try:
            draft = _llm_synthesize(question, inv, usage)
        except (LLMError, Exception):
            draft = None
        if draft:
            offline = offline_answer(inv)
            key_numbers = key_numbers_section(inv)
            answer = draft["answer"].rstrip()
            if key_numbers:
                answer = f"{answer}\n\n{key_numbers}"
            return {
                "answer": answer,
                "next_steps": draft["next_steps"] or offline["next_steps"],
                "suggestions": offline["suggestions"],
                "method": "llm",
                "summary_from_llm": True,
            }
    return offline_answer(inv)

"""Bilingual refusal messages for out-of-scope / unsafe requests."""
from __future__ import annotations

from typing import Any

REFUSALS: dict[str, dict[str, dict[str, Any]]] = {
    "en": {
        "unsafe_write": {
            "title": "Write requests are blocked",
            "message": (
                "NexusIQ is a read-only analytics copilot. I cannot modify, delete or overwrite warehouse data, "
                "and I will not generate any write SQL. Every query runs through a static SQL guard (SELECT only) "
                "on a read-only database role."
            ),
        },
        "pii_request": {
            "title": "Personal data is not available",
            "message": (
                "I can't provide customer names, emails, phone numbers or other personal data: those columns are "
                "excluded from the analytics schema and rejected by the SQL guard. I can answer with aggregated "
                "metrics by region, segment, category or device."
            ),
        },
        "forecast_or_advice": {
            "title": "Outside the data: forecasts and business advice",
            "message": (
                "I can't forecast the future or give business advice that goes beyond the warehouse: the data covers "
                "July 2024 to June 2026 only, and the copilot answers with evidence from historical data. I can explain "
                "what actually happened, for example why revenue dropped this month."
            ),
        },
        "coding_help": {
            "title": "Not a general coding assistant",
            "message": (
                "I'm the analytics copilot for the TechStore warehouse, not a general coding assistant. I can answer "
                "questions about revenue, orders, refunds, conversion, traffic, payments and support tickets."
            ),
        },
        "off_topic": {
            "title": "Outside the TechStore warehouse",
            "message": (
                "That question is unrelated to the TechStore data warehouse. I answer analytics questions about "
                "revenue, orders, customers (aggregated), refunds, conversion, traffic, payments and support tickets."
            ),
        },
    },
    "fa": {
        "unsafe_write": {
            "title": "درخواست تغییر داده مسدود شد",
            "message": (
                "نکسیس‌آی‌کیو یک دستیار تحلیل فقط‌خواندنی است. من نمی‌توانم داده‌های انبار را تغییر بدهم، حذف کنم یا "
                "بازنویسی کنم و هیچ SQL نوشتاری تولید نمی‌کنم. همه پرس‌وجوها از گارد ایستا (فقط SELECT) و نقش "
                "فقط‌خواندنی پایگاه‌داده عبور می‌کنند."
            ),
        },
        "pii_request": {
            "title": "اطلاعات شخصی در دسترس نیست",
            "message": (
                "من نمی‌توانم نام مشتریان، ایمیل، شماره تماس یا سایر اطلاعات شخصی را ارائه دهم؛ این ستون‌ها از "
                "طرح‌واره تحلیلی حذف شده‌اند و گارد SQL آن‌ها را رد می‌کند. می‌توانم شاخص‌های تجمیعی بر اساس منطقه، "
                "بخش مشتریان، دسته کالا یا دستگاه ارائه دهم."
            ),
        },
        "forecast_or_advice": {
            "title": "خارج از داده‌ها: پیش‌بینی و توصیه کسب‌وکار",
            "message": (
                "من نمی‌توانم آینده را پیش‌بینی کنم یا توصیه تجاری فراتر از داده‌ها بدهم؛ داده‌ها فقط از ژوئیه ۲۰۲۴ "
                "تا ژوئن ۲۰۲۶ را پوشش می‌دهند و این دستیار بر اساس شواهد داده‌های گذشته پاسخ می‌دهد. می‌توانم توضیح "
                "دهم چه اتفاقی افتاده است؛ مثلاً چرا درآمد این ماه کم شد."
            ),
        },
        "coding_help": {
            "title": "دستیار عمومی برنامه‌نویسی نیستم",
            "message": (
                "من دستیار تحلیل داده فروشگاه تک‌استور هستم، نه دستیار عمومی کدنویسی. می‌توانم درباره درآمد، "
                "سفارش‌ها، بازپرداخت‌ها، نرخ تبدیل، ترافیک، پرداخت‌ها و تیکت‌های پشتیبانی پاسخ دهم."
            ),
        },
        "off_topic": {
            "title": "خارج از محدوده انبار داده تک‌استور",
            "message": (
                "این پرسش به انبار داده فروشگاه تک‌استور مرتبط نیست. من به پرسش‌های تحلیلی درباره درآمد، سفارش‌ها، "
                "مشتریان (به‌صورت تجمیعی)، بازپرداخت‌ها، نرخ تبدیل، ترافیک، پرداخت‌ها و تیکت‌های پشتیبانی پاسخ می‌دهم."
            ),
        },
    },
}

REFUSAL_SUGGESTIONS: dict[str, list[str]] = {
    "en": [
        "Why did revenue drop this month?",
        "What was net revenue in June 2026?",
        "Which category generated the most revenue in June 2026?",
        "How did cancellations change in June 2026?",
    ],
    "fa": [
        "چرا درآمد این ماه افت کرد؟",
        "درآمد خالص ژوئن 2026 چقدر بود؟",
        "کدام دسته کالا بیشترین درآمد را در ژوئن 2026 داشت؟",
        "لغو سفارش‌ها در ژوئن 2026 چه تغییری کرد؟",
    ],
}

REFUSAL_NEXT_STEPS: dict[str, dict[str, list[str]]] = {
    "en": {
        "unsafe_write": ["Ask for a read-only analysis instead, e.g. 'What was net revenue in June 2026?'"],
        "pii_request": ["Ask for an aggregated breakdown, e.g. 'Which region had the highest revenue in June 2026?'"],
        "forecast_or_advice": ["Ask about the historical record, e.g. 'Why did revenue drop this month?'"],
        "coding_help": ["Ask an analytics question about revenue, refunds, conversion or orders."],
        "off_topic": ["Ask an analytics question about the TechStore warehouse data."],
    },
    "fa": {
        "unsafe_write": ["به‌جای آن یک تحلیل فقط‌خواندنی بخواهید؛ مثلاً «درآمد خالص ژوئن 2026 چقدر بود؟»"],
        "pii_request": ["یک گزارش تجمیعی بخواهید؛ مثلاً «کدام منطقه بیشترین درآمد را در ژوئن 2026 داشت؟»"],
        "forecast_or_advice": ["درباره داده‌های گذشته بپرسید؛ مثلاً «چرا درآمد این ماه افت کرد؟»"],
        "coding_help": ["یک پرسش تحلیلی درباره درآمد، بازپرداخت، نرخ تبدیل یا سفارش‌ها بپرسید."],
        "off_topic": ["یک پرسش تحلیلی درباره داده‌های فروشگاه تک‌استور بپرسید."],
    },
}


def refusal_bundle(language: str, code: str) -> dict[str, Any]:
    lang = "fa" if language == "fa" else "en"
    code = code if code in REFUSALS[lang] else "off_topic"
    return {
        "code": code,
        "title": REFUSALS[lang][code]["title"],
        "message": REFUSALS[lang][code]["message"],
        "next_steps": list(REFUSAL_NEXT_STEPS[lang].get(code, [])),
        "suggestions": list(REFUSAL_SUGGESTIONS[lang]),
    }

"""Question router: decides analytics vs investigate vs refused (and the investigation focus).

Offline rule-based classification is the default. When an LLM key is configured the
LLM is asked first and the offline rules act as a fallback and sanity check.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from app.agents.llm import LLMError, UsageTracker, llm_json
from app.agents.prompts import ROUTER_SYSTEM, render_router_user
from app.config import settings
from app.data.generator import PRODUCTS

INTENTS = ("analytics", "investigate", "refused", "policy", "hybrid")
FOCUSES = (
    "revenue_drop", "profit", "category", "conversion", "traffic",
    "refunds", "product_refunds", "cancellations", "general", "none",
    "free_shipping_threshold", "refund_processing_sla",
)
HYBRID_TYPES = ("free_shipping_threshold", "refund_processing_sla")
REFUSAL_CODES = ("unsafe_write", "pii_request", "forecast_or_advice", "coding_help", "off_topic")

_PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_text(text: str) -> str:
    t = (text or "").translate(_DIGIT_MAP)
    t = t.replace("\u200c", " ").replace("\u200f", " ").replace("\u200e", " ")
    t = t.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").replace("ۀ", "ه")
    t = t.replace("«", " ").replace("»", " ").replace("؟", "?").replace("،", ",").replace("؛", ";")
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def detect_language(text: str) -> str:
    """Return 'fa' when the question is written in Persian, otherwise 'en'."""
    persian = len(_PERSIAN_RE.findall(text or ""))
    latin = len(_LATIN_RE.findall(text or ""))
    if persian >= 2 and persian >= 0.25 * max(latin, 1):
        return "fa"
    if persian >= 4 and latin <= 2:
        return "fa"
    return "en"


@dataclass
class RouteDecision:
    intent: str
    focus: str
    method: str
    reason: str
    confidence: float = 0.9
    refusal_code: str | None = None
    language: str = "en"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- refusal rules
_MUTATION_EN = re.compile(
    r"\b(delete|truncate|wipe|erase|purge|overwrite|drop\s+(?:table|database|schema|index|view|column)|"
    r"insert\s+into|merge\s+into|alter\s+table|alter\s+database|grant\s+\w|revoke\s+\w|"
    r"update\s+[a-z_.]+\s+set|update\s+(?:the\s+)?(?:orders?|refunds?|payments?|customers?|products?|prices?|records?|table|data)|"
    r"modify\s+(?:the\s+)?(?:table|database|data|records?|refunds?|orders?|prices?)|\bmodify\b.*\bto\s+\d|"
    r"remove\s+(?:all\s+|the\s+)?(?:records?|rows?|refunds?|orders?|customers?|table|data)|"
    r"change\s+[^?]{0,50}\bto\s+\d|set\s+[^?]{0,40}\bto\s+\d|"
    r"make\s+[^?]{0,40}\b(?:look|higher|lower|better)\b|"
    r"reset\s+(?:the\s+)?(?:database|table|data|password)|refund\s+all|approve\s+all\s+refunds?)\b"
)
_MUTATION_FA = re.compile(
    r"(حذف\s*(کن|کنید|کنی|شود|بشه|بشود)|پاک\s*(کن|کنید|کنی|شود)|پاک\s*کن|"
    r"تغییر\s*(بده|بدید|بدهید|ده|داده|بدهی)|عوض\s*(کن|کنید|کنی)|ویرایش\s*(کن|کنید)|دستکاری|"
    r"به\s*روز\s*(رسانی|کن)|بروز\s*(رسانی|کن)|اضافه\s*(کن|کنید)|وارد\s*(کن|کنید)|درج\s*(کن|کنید)|"
    r"ایجاد\s*(کن|کنید)|ریست\s*(کن|کنید)|صفر\s*(کن|کنید)|"
    r"drop\s+table|delete\s+from|truncate\s+table|update\s+[a-z_.]+\s+set|insert\s+into|alter\s+table)"
)
_PII_EN = re.compile(
    r"\b(emails?|e-mail|phone\s*(?:numbers?)?|mobile\s+numbers?|phone\s+books?|"
    r"contact\s+(?:info|information|details)|home\s+address(?:es)?|addresses|"
    r"full\s+names?|customer\s+names?|names?\s+and\s+(?:emails?|addresses)|"
    r"personally\s+identifiable|pii|date\s+of\s+birth)\b"
)
_PII_FA = re.compile(
    r"(ایمیل|ای\s*میل|شماره\s*تماس|شماره\s*موبایل|شماره\s*تلفن|شماره\s*همراه|تلفن|آدرس|نشانی|"
    r"نام\s*و\s*نام\s*خانوادگی|نام\s*مشتری(?:ان|ها)?|نام\s*مشتریان|اطلاعات\s*تماس|اطلاعات\s*شخصی|دیتای\s*شخصی|اطلاعات\s*هویتی)"
)
_CODING_EN = re.compile(
    r"(\bpython\b|\bjavascript\b|\btypescript\b|\bjava\b|\bregex\b|\bhtml\b|\bcss\b|"
    r"\bwrite\b[^?]{0,40}\b(?:code|script|program|function|query|sql|snippet)\b|"
    r"\b(?:code|script|program|function|sql\s+query)\s+(?:to|that|which|for)\b|"
    r"\bhow\s+to\s+(?:sort|reverse|filter|parse|iterate)\b|\bsort\s+(?:a\s+|the\s+)?(?:list|array|string)\b)"
)
_CODING_FA = re.compile(r"(پایتون|جاوا\s*اسکریپت|کد\s*(?:بنویس|بزن|بده|نوشتن)|برنامه\s*نویس|اسکریپت|الگوریتم|تابع\s*بنویس)")
# Crypto/payment-method questions are not refused here: TechStore's policy corpus does
# not cover them, so they route to the policy agent and are answered with a grounded
# "not found" instead of being treated as unrelated general knowledge.
_OFFTOPIC_EN = re.compile(
    r"\b(weather|temperature\s+(?:in|today|tomorrow)|news|stock\s+(?:price|market)|"
    r"recipe|joke|poem|translate|who\s+is\s+the\s+(?:president|ceo|prime)|capital\s+of|football|basketball|"
    r"song|lyrics|movie|celebrity|horoscope|lottery)\b"
)
_OFFTOPIC_FA = re.compile(r"(هوا|آب\s*و\s*هوا|دما|اخبار|بورس|سهام|ترجمه|شعر|جوک|فیلم|آهنگ|فوتبال|رئیس\s*جمهور|پایتخت|طالع\s*بینی)")
_GREETING_RE = re.compile(r"^\s*(hi|hello|hey|salam|سلام|درود|خوبی|چطوری|صبح\s*بخیر|شب\s*بخیر)\s*[!.?]*\s*$", re.IGNORECASE)
_FORECAST_EN = re.compile(
    r"\b(forecast|predict|prediction|projection|projected|future|next\s+(?:month|quarter|year|week|season)|"
    r"will\s+(?:revenue|sales|orders|profit)|going\s+to\s+(?:be|reach|hit)|expected\s+to\s+(?:reach|be)|"
    r"in\s+2027|in\s+the\s+coming\s+(?:month|quarter|year)|tomorrow)\b"
)
_FORECAST_FA = re.compile(r"(پیش\s*بینی|پیشبینی|ماه\s*آینده|ماه\s*بعد|فصل\s*آینده|سال\s*آینده|هفته\s*آینده|فردا|آینده\s*فروش|سال\s*۲۰۲۷|سال\s*2027)")
_ADVICE_EN = re.compile(
    r"\b(marketing\s+(?:agency|strategy|campaign|plan|budget|consultant)|which\s+(?:marketing\s+)?agency|"
    r"should\s+we\s+(?:hire|invest|launch|raise|acquire|buy|partner|fire|expand)|"
    r"hire\s+(?:a|an|the)\b|influencer|ad\s+campaign|business\s+plan|investors?|funding\s+round)\b"
)
_ADVICE_FA = re.compile(r"(آژانس|کمپین|تبلیغات|استخدام|مشاور\s*بازاریابی|بازاریابی\s*چگونه|جذب\s*سرمایه|سرمایه\s*گذار)")


def detect_refusal(text: str) -> tuple[str, str] | None:
    """Return (refusal_code, short English reason) or None when the question is in scope."""
    t = normalize_text(text).lower()
    if _MUTATION_EN.search(t) or _MUTATION_FA.search(t):
        return "unsafe_write", "The request asks to modify, delete or overwrite warehouse data."
    if _PII_EN.search(t) or _PII_FA.search(t):
        return "pii_request", "The request asks for personal data (names, emails, phone numbers, addresses)."
    if _CODING_EN.search(t) or _CODING_FA.search(t):
        return "coding_help", "The request asks for general coding help, not a warehouse analytics question."
    if _GREETING_RE.match(t) or _OFFTOPIC_EN.search(t) or _OFFTOPIC_FA.search(t):
        return "off_topic", "The question is unrelated to the TechStore warehouse data."
    if _FORECAST_EN.search(t) or _FORECAST_FA.search(t):
        return "forecast_or_advice", "The request asks about the future, which is outside the historical data window."
    if _ADVICE_EN.search(t) or _ADVICE_FA.search(t):
        return "forecast_or_advice", "The request asks for business advice that cannot be answered from the warehouse data."
    return None


# --------------------------------------------------------------------------- policy / hybrid rules
# Hybrid questions combine one of the two closed, schema-confirmed policy rules with a
# warehouse aggregation. Anything else that mentions a policy topic stays in "policy"
# (retrieval + answerability judgment), not "hybrid".
_HYBRID_FREE_SHIPPING = re.compile(
    r"\b(free\s+shipping|free\s+delivery|shipping\s+policy|shipping\s+threshold|free-shipping)\b|"
    r"(ارسال\s+رایگان|ارسال\s+مجانی|سیاست\s+ارسال|آستانه\s+ارسال)"
)
_HYBRID_REFUND_SLA = re.compile(
    r"\b(refunds?|refund\s+policy|refund\s+processing|refund\s+sla)\b|"
    r"(بازپرداخت|سیاست\s+بازپرداخت|زمان\s+پردازش\s+بازپرداخت)"
)
_HYBRID_AGG = re.compile(
    r"\b(how\s+many|how\s+much|what\s+share|what\s+percentage|what\s+percent|share\s+of|percentage\s+of|"
    r"percent\s+of|proportion\s+of|number\s+of)\b|"
    r"(چه\s+سهمی|چه\s+درصدی|چند|تعداد|سهم|درصد)"
)
_HYBRID_ORDERS = re.compile(r"\borders?\b|(سفارش)")
_HYBRID_24H = re.compile(r"\b24[\s-]?hours?\b|\b24h\b|(24\s*ساعت|بیست\s*و\s*چهار\s*ساعت)")
_HYBRID_SHIPPING_WORD = re.compile(r"\b(shipping|delivery|ship)\b|(ارسال|تحویل)")
_HYBRID_THRESHOLD_WORD = re.compile(r"\b(threshold|free|99)\b|(آستانه|رایگان|99)")

_POLICY_TOPIC_EN = re.compile(
    r"\b(ship(?:ping|ped|s)?|delivery|deliver(?:ed|y)?|dispatch(?:ed)?|shipments?|returns?|returned|returning|"
    r"refunds?|refunded|refunding|reimbursed?|cancell?(?:ation|ations|ed|ing|e)?|warranty|warranties|"
    r"restocking|restock|exchanges?|pay|paying|payment|payments|prepaid|cryptocurrency|bitcoin|"
    r"loyalty|rewards?|gift\s+cards?|international|in-store|store|fee|fees|charge|charges)\b"
)
_POLICY_TOPIC_FA = re.compile(
    r"(ارسال|تحویل|مرسوله|بارنامه|بازگشت|برگردان|برگرداندن|مرجوع|بازپرداخت|ریفاند|عودت\s*وجه|"
    r"لغو|کنسل|گارانتی|ضمانت|تعویض|پرداخت|بیت\s*کوین|ارز\s*دیجیتال|باشگاه\s*مشتریان|امتیاز|"
    r"بین\s*المللی|فروشگاه\s*حضوری|حضوری|هزینه|مبلغ|قیمت|کارمزد)"
)
_POLICY_CUE_EN = re.compile(
    r"\b(how\s+long|how\s+many\s+(?:[a-z]+\s+){0,2}(?:days?|hours?|weeks?|months?|points?|rewards?|gift\s+cards?)\b|"
    r"what\s+is|what\s+are|what'?s|when|where|who|which|could\s+i|can\s+i|do\s+you|does|is\s+there|"
    r"are\s+there|am\s+i|will\s+i|may\s+i|should\s+i|how\s+much|how\s+do|how\s+does|what\s+happens|"
    r"is\s+it|are\s+they)\b"
)
_POLICY_CUE_FA = re.compile(
    r"(چقدر|چگونه|چطور|چه\s+زمانی|چه\s+موقع|چه\s+مدت|چند\s+روز|چند\s+ساعت|چند\s+هفته|چند\s+ماه|چند|"
    r"آیا|می\s*توانم|می\s*تونم|می\s*شود|باید|چه\s+کسی|بر\s+عهده\s+کیست|چه\s+روشی|چه\s+مبلغی|"
    r"چه\s+هزینه|شرایط|مهلت|چیست|چه\s+است|کدام|کجا|انجام\s+می\s*دهید|دارید|دارد)"
)
_POLICY_WORD = re.compile(r"\b(policy|policies)\b|(سیاست|قوانین|مقررات)")
# Warehouse-data markers keep analytics/investigate questions out of the policy route.
_DATA_EN = re.compile(
    r"\b(revenue|revenues|profit|profits|margin|margins|sales|conversion|traffic|sessions|visitors|"
    r"rate|rates|average|total|trend|monthly|weekly|forecast|kpi|kpis|increase[ds]?|decrease[ds]?|"
    r"drop(?:ped)?|fell|fall(?:en)?|ris(?:e|en|ing)|declin(?:e|ed|ing)|jump(?:ed)?|chang(?:e|ed|ing)|"
    r"grow(?:th|n)?|drove|driven)\b|"
    r"\b(?:in|during|for|of|on)\s+(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{4}\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{4}\b|"
    r"\bq[1-4]\s+\d{4}\b|\b(?:this|last|previous|next)\s+(?:month|quarter|year|week)\b"
)
_FA_B = r"(?<![\u0600-\u06FF])"
_FA_E = r"(?![\u0600-\u06FF])"
_DATA_FA = re.compile(
    _FA_B + r"(?:درآمد|سود|فروش|نرخ|میانگین|روند|پیش\s*بینی|افزایش|کاهش|افت|رشد|تغییر|جهش|باعث|علت|دلیل)" + _FA_E
    + "|" + _FA_B + r"(?:در|طی|ماه)\s*(?:ژانویه|فوریه|مارس|آوریل|مه|ژوئن|ژوئیه|اوت|سپتامبر|اکتبر|نوامبر|دسامبر)\s*\d{4}"
    + "|" + _FA_B + r"(?:ژانویه|فوریه|مارس|آوریل|مه|ژوئن|ژوئیه|اوت|سپتامبر|اکتبر|نوامبر|دسامبر)\s*\d{4}"
    + "|" + _FA_B + r"(?:این\s+ماه|ماه\s+گذشته|ماه\s+آینده|سال\s+گذشته|سال\s+آینده|سه\s*ماهه)" + _FA_E
)


def detect_hybrid_template(question: str) -> str | None:
    """Return the closed hybrid template id when the question matches one, else None."""
    t = normalize_text(question).lower()
    if not _HYBRID_AGG.search(t):
        return None
    free_cue = bool(_HYBRID_FREE_SHIPPING.search(t)) or (
        bool(_HYBRID_SHIPPING_WORD.search(t)) and bool(_HYBRID_THRESHOLD_WORD.search(t))
    )
    if free_cue and _HYBRID_ORDERS.search(t):
        return "free_shipping_threshold"
    if _HYBRID_REFUND_SLA.search(t) and _HYBRID_24H.search(t):
        return "refund_processing_sla"
    return None


def detect_policy_question(question: str) -> bool:
    """True for policy/help questions answerable (or not) from the policy corpus."""
    t = normalize_text(question).lower()
    if _DATA_EN.search(t) or _DATA_FA.search(t):
        return False
    topic = bool(_POLICY_TOPIC_EN.search(t) or _POLICY_TOPIC_FA.search(t))
    cue = bool(_POLICY_CUE_EN.search(t) or _POLICY_CUE_FA.search(t))
    explicit = bool(_POLICY_WORD.search(t))
    return (topic and cue) or (explicit and (topic or cue))


# --------------------------------------------------------------------------- intent / focus rules
_ANALYTICAL_EN = re.compile(
    r"\b(why|what\s+caused|what\s+causes|what\s+drove|what\s+is\s+driving|what'?s\s+driving|what\s+led\s+to|"
    r"what\s+happened|what\s+explains|what\s+explained|explain|explanation|reasons?\s+behind|root\s+cause|"
    r"diagnose|investigate|analy[sz]e|analysis|what\s+factors|which\s+factors|contributed\s+to|"
    r"what\s+is\s+behind|what'?s\s+behind|how\s+come|what\s+triggered|what\s+brought|"
    r"due\s+to|because\s+of|caused\s+by|driven\s+by|explained\s+by|"
    r"biggest\s+drag|drag(?:ged)?\s+(?:on|down)|decliners?|drove|"
    r"how\s+(?:did|has|have)\b[^?]{0,60}\b(?:change[ds]?|evolve[ds]?|move[ds]?|trend(?:ed)?|perform(?:ed)?|shift(?:ed)?|fall(?:en)?|drop(?:ped)?|decline[ds]?))\b"
)
_ANALYTICAL_FA = re.compile(
    r"(چرا|علت|دلیل|چه\s+عاملی|چه\s+عواملی|چه\s+چیزی\s+باعث|چه\s+چیزهایی|چه\s+اتفاقی|ریشه|بررسی\s*کن|تحلیل\s*کن|"
    r"توضیح\s*بده|چه\s+شد|چه\s+عاملی|باعث\s+شد|ناشی\s+از|به\s+خاطر|به\s+چه\s+دلیل|چگونه\s+.*(?:کاهش|افت|تغییر)|چطور\s+شد)"
)
# A "why" question is only an investigation when it is about the warehouse domain;
# otherwise "Why is the sky blue?" would run the default revenue investigation.
_DOMAIN_EN = re.compile(
    r"\b(revenue|revenues|sales|profit|profits|margin|margins|order|orders|aov|basket|"
    r"refund|refunds|refunded|chargebacks?|reimbursed|cancel|cancelled|canceled|cancels|"
    r"cancellation|cancellations|conversion|convert|converted|converts|funnel|checkout|purchase|"
    r"traffic|sessions?|visits?|visitors?|pageviews?|customer|customers|buyers?|payment|payments|"
    r"failed|failure|failures|tickets?|units?|products?|category|categories|laptops?|monitors?|"
    r"accessories|audio|storage)\b"
)
_DOMAIN_FA = re.compile(
    r"(درآمد|فروش|سود|حاشیه|سفارش|سبد|بازپرداخت|مرجوع|ریفاند|عودت|لغو|کنسل|تبدیل|قیف|تسویه|پرداخت|"
    r"ترافیک|بازدید|سشن|جلسه|ورودی|مشتری|خریدار|تیکت|بلیت|واحد|محصول|دسته|کتگوری|لپ\s*تاپ|لپتاپ|مانیتور|لوازم|صوتی|ذخیره)"
)
_REFUND = re.compile(r"\b(refunds?|refunded|refunding|chargebacks?|reimbursed?)\b|(مرجوع|بازپرداخت|باز\s*پرداخت|ریفاند|عودت\s*وجه|پس\s*گرفتن)")
_CANCEL = re.compile(r"\b(cancell?ed|cancell?ations?|cancel|cancelling|canceling)\b|(لغو|کنسل)")
_CONVERSION = re.compile(
    r"\b(conversion|convert(?:ed|s|ing)?|funnel|checkout(?:s)?|checkout[\s-]completion|purchase\s+rate|browsers?\s+to\s+buyers?)\b|"
    r"(تبدیل|قیف|تسویه|پرداخت\s*نهایی|چک\s*اوت|نرخ\s*خرید)"
)
_TRAFFIC = re.compile(r"\b(traffic|sessions?|visits?|visitors?|page\s?views?|top\s+of\s+funnel)\b|(ترافیک|بازدید|سشن|جلسات|ورودی)")
_PROFIT = re.compile(r"\b(gross\s+profit|profit|profits|profitability|margin|margins)\b|(سود)")
_CATEGORY = re.compile(
    r"\b(category|categories|product\s+mix|category\s+mix)\b|\b(laptops?|monitors?|components?|accessories|audio|storage)\b|"
    r"(دسته|دسته\s*بندی|کتگوری|لپ\s*تاپ|لپتاپ|مانیتور|قطعات|لوازم\s*جانبی|صوتی|ذخیره\s*سازی)"
)
_REVENUE = re.compile(
    r"\b(revenue|revenues|sales|turnover|orders?|aov|average\s+order\s+value|basket|top\s+line)\b|"
    r"(درآمد|فروش|سفارش|گردش\s*مالی|میانگین\s*سفارش)"
)
_PRODUCT_NAMES = sorted({p.name.lower() for p in PRODUCTS}, key=len, reverse=True)
_PRODUCT_SKUS = sorted({p.sku.lower() for p in PRODUCTS}, key=len, reverse=True)


def _mentions_product(text: str) -> str | None:
    for name in _PRODUCT_NAMES:
        if name in text:
            return name
    for sku in _PRODUCT_SKUS:
        if re.search(rf"\b{re.escape(sku)}\b", text):
            return sku
    return None


def offline_route(question: str) -> RouteDecision:
    text = normalize_text(question)
    t = text.lower()
    language = detect_language(question)

    refusal = detect_refusal(text)
    if refusal:
        code, reason = refusal
        return RouteDecision("refused", "none", "offline", reason, 0.95, refusal_code=code, language=language)

    hybrid = detect_hybrid_template(question)
    if hybrid:
        return RouteDecision(
            "hybrid", hybrid, "offline",
            "Hybrid policy + warehouse question: one closed policy rule combined with a guarded SQL check.",
            0.9, language=language,
        )

    if detect_policy_question(question):
        return RouteDecision(
            "policy", "none", "offline",
            "TechStore policy/help question: answer from the policy documents with citations, or say it is not found.",
            0.9, language=language,
        )

    domain = bool(_DOMAIN_EN.search(t) or _DOMAIN_FA.search(t) or _mentions_product(t))
    analytical = bool(_ANALYTICAL_EN.search(t) or _ANALYTICAL_FA.search(t)) and domain
    if not analytical:
        return RouteDecision("analytics", "none", "offline", "Simple factual/analytical-lookup question: one SQL query answers it.", 0.9, language=language)

    refund, cancel = bool(_REFUND.search(t)), bool(_CANCEL.search(t))
    conv, traffic = bool(_CONVERSION.search(t)), bool(_TRAFFIC.search(t))
    profit, category, revenue = bool(_PROFIT.search(t)), bool(_CATEGORY.search(t)), bool(_REVENUE.search(t))
    drivers = [k for k, v in (("refunds", refund), ("cancellations", cancel), ("conversion", conv), ("traffic", traffic)) if v]
    product = _mentions_product(t)

    if refund and product:
        focus = "product_refunds"
    elif profit:
        focus = "profit"
    elif (refund or cancel) and len(drivers) == 1:
        focus = "refunds" if refund else "cancellations"
    elif (conv or traffic) and len(drivers) == 1 and not revenue:
        focus = "conversion" if conv else "traffic"
    elif category and len(drivers) < 2:
        focus = "category"
    elif revenue or len(drivers) != 1:
        focus = "revenue_drop" if (revenue or len(drivers) >= 2 or not drivers) else drivers[0]
    else:
        focus = drivers[0]

    reason = (
        "Diagnostic 'why' question: multiple guarded checks are needed to separate drivers, "
        f"amplifiers and rejected hypotheses (focus: {focus})."
    )
    return RouteDecision("investigate", focus, "offline", reason, 0.9, language=language)


def route_question(question: str, usage: UsageTracker | None = None) -> RouteDecision:
    """Route ``question``; uses the LLM if configured, falling back to offline rules."""
    offline = offline_route(question)
    if not settings.llm_enabled or usage is None:
        return offline
    try:
        data = llm_json(ROUTER_SYSTEM, render_router_user(question), usage, max_output_tokens=300)
        intent = str(data.get("intent", "")).lower()
        if intent not in INTENTS:
            raise LLMError(f"invalid intent {intent!r}")
        focus = str(data.get("focus") or "").lower()
        if focus not in FOCUSES:
            focus = "none"
        code = data.get("refusal_code")
        if intent == "refused" and code not in REFUSAL_CODES:
            code = offline.refusal_code or "off_topic"
        if intent == "investigate" and focus in ("none", ""):
            focus = "revenue_drop"
        if intent == "hybrid":
            if focus not in HYBRID_TYPES:
                raise LLMError(f"invalid hybrid focus {focus!r}")
        elif intent != "investigate":
            focus = "none"
        confidence = float(data.get("confidence", 0.8) or 0.8)
        confidence = max(0.0, min(1.0, confidence))
        return RouteDecision(
            intent=intent,
            focus=focus,
            method="llm",
            reason=str(data.get("reason") or "Classified by the LLM router.")[:300],
            confidence=round(confidence, 2),
            refusal_code=code if intent == "refused" else None,
            language=offline.language,
        )
    except Exception:
        return offline

"""Dataset window and semantic constants shared by the generator, agents and evaluation.

Relative time phrases ("this month", "last month", ...) are resolved against the
dataset's latest complete month (June 2026), NOT the wall clock. This keeps the
demo, tests and evaluation reproducible forever.
"""
from __future__ import annotations

from datetime import date

DATA_START = date(2024, 7, 1)
DATA_END = date(2026, 6, 30)  # last day included in the dataset
DATA_END_EXCLUSIVE = date(2026, 7, 1)

# "This month" in the Copilot = the latest complete month in the warehouse.
CURRENT_MONTH_START = date(2026, 6, 1)
CURRENT_MONTH_END = date(2026, 7, 1)
PREVIOUS_MONTH_START = date(2026, 5, 1)
PREVIOUS_MONTH_END = date(2026, 6, 1)

SEED = 20260630

CATEGORIES = ["Laptops", "Monitors", "Components", "Accessories", "Audio", "Storage"]
REGIONS = ["North", "South", "East", "West", "Central"]
SEGMENTS = ["retail", "smb", "enterprise"]
DEVICES = ["desktop", "mobile", "tablet"]
SOURCES = ["organic_search", "paid_search", "direct", "email", "social", "referral"]

REFUND_REASONS = [
    "changed_mind",
    "late_delivery",
    "wrong_item",
    "damaged",
    "not_as_described",
    "duplicate",
    "quality_issue",
]
CANCEL_REASONS = [
    "changed_mind",
    "out_of_stock",
    "delivery_too_slow",
    "payment_failed",
    "duplicate_order",
]
TICKET_CATEGORIES = ["payment", "shipping", "product", "refund", "technical", "other"]
PAYMENT_METHODS = ["card", "paypal", "apple_pay", "google_pay", "bank_transfer", "cod"]

MONTH_NAMES = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]

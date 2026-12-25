"""Deterministic synthetic data generator for the TechStore warehouse.

The generator plants four deliberate anomalies in June 2026 (the latest complete
month), which the demo question and evaluation rely on:

1. Laptops revenue collapses (mobile checkout conversion drop + laptop cancellations + laptop refunds).
2. Mobile conversion drops at the final checkout step while traffic stays stable.
3. Cancellation rate jumps, concentrated in orders that contain a laptop.
4. Refunds jump, concentrated in Laptops and specifically the NovaBook Pro 14.

July 2024 .. June 2026 (24 months). Everything is seeded and reproducible.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np

from app.data.constants import (
    DATA_END,
    DATA_START,
    DEVICES,
    REGIONS,
    SEED,
    SOURCES,
    TICKET_CATEGORIES,
)

# ---------------------------------------------------------------------------
# Tunable simulation parameters (single place for calibration)
# ---------------------------------------------------------------------------
BASE_SESSIONS_PER_DAY = 800.0
SESSION_TREND_PER_DAY = 0.00040
CONV_TREND_PER_DAY = 0.00008

DEVICE_MIX = {"desktop": 0.42, "mobile": 0.50, "tablet": 0.08}
SOURCE_MIX = {
    "organic_search": 0.34,
    "paid_search": 0.22,
    "direct": 0.18,
    "email": 0.10,
    "social": 0.09,
    "referral": 0.07,
}
BASE_CONVERSION = {"desktop": 0.030, "mobile": 0.019, "tablet": 0.0235}
SOURCE_CONV_MULT = {
    "organic_search": 1.00,
    "paid_search": 0.90,
    "direct": 1.15,
    "email": 1.22,
    "social": 0.85,
    "referral": 1.05,
}
# June 2026: mobile checkout/payment problem
ANOMALY_START = date(2026, 6, 1)
JUNE_CONV_MULT = {"desktop": 0.98, "mobile": 0.72, "tablet": 0.96}

P_PRODUCT_VIEW = 0.56
P_ADD_TO_CART = 0.19
P_CHECKOUT_NON_PURCHASE = 0.30  # among add-to-cart sessions that do not purchase

ITEM_COUNT_P = [0.55, 0.30, 0.12, 0.03]  # 1..4 drawn product slots per order
CATEGORY_UNIT_WEIGHTS = {
    "Laptops": 0.110,
    "Monitors": 0.125,
    "Components": 0.155,
    "Accessories": 0.250,
    "Storage": 0.190,
    "Audio": 0.170,
}

SEASONALITY = {
    1: 0.88, 2: 0.93, 3: 1.00, 4: 1.00, 5: 1.00, 6: 1.00,
    7: 0.95, 8: 0.97, 9: 1.02, 10: 1.03, 11: 1.22, 12: 1.30,
}
WEEKDAY_FACTOR = [0.97, 1.00, 1.01, 1.02, 1.05, 1.12, 1.10]  # Mon..Sun


@dataclass(frozen=True)
class ProductDef:
    product_id: int
    sku: str
    name: str
    brand: str
    category: str
    unit_price: float
    unit_cost: float
    launch_date: date
    weight: float  # within-category popularity


PRODUCTS: list[ProductDef] = [
    ProductDef(1, "NS-LP-14P", "NovaBook Pro 14", "NovaTech", "Laptops", 1499, 1050, date(2024, 1, 15), 0.22),
    ProductDef(2, "NS-LP-16P", "NovaBook Pro 16", "NovaTech", "Laptops", 1999, 1420, date(2024, 1, 15), 0.12),
    ProductDef(3, "NS-LP-13A", "NovaBook Air 13", "NovaTech", "Laptops", 949, 650, date(2024, 3, 1), 0.16),
    ProductDef(4, "NS-LP-15A", "NovaBook Air 15", "NovaTech", "Laptops", 1149, 790, date(2024, 3, 1), 0.11),
    ProductDef(5, "TT-G7-17", "Titan G7 Gaming 17", "Titan", "Laptops", 2399, 1780, date(2024, 5, 1), 0.06),
    ProductDef(6, "TT-G5-15", "Titan G5 Gaming 15", "Titan", "Laptops", 1699, 1250, date(2024, 5, 1), 0.09),
    ProductDef(7, "LD-SB-14", "SlateBook 14", "Ledgerly", "Laptops", 749, 520, date(2024, 2, 1), 0.14),
    ProductDef(8, "LD-SF-14", "SlateBook Flex 14", "Ledgerly", "Laptops", 1099, 760, date(2025, 2, 1), 0.10),
    ProductDef(9, "MR-UC-DOCK", "Meridian USB-C Dock", "Meridian", "Accessories", 129, 62, date(2023, 8, 1), 0.22),
    ProductDef(10, "MR-WM-01", "Meridian Wireless Mouse", "Meridian", "Accessories", 39, 14, date(2023, 8, 1), 0.25),
    ProductDef(11, "KT-MK-01", "Kestrel Mechanical Keyboard", "Kestrel", "Accessories", 99, 44, date(2023, 9, 1), 0.20),
    ProductDef(12, "VT-C65", "Volt Pro 65W Charger", "Volt", "Accessories", 49, 18, date(2023, 10, 1), 0.23),
    ProductDef(13, "TR-LS-14", "Trailhead Laptop Sleeve 14", "Trailhead", "Accessories", 29, 9, date(2023, 11, 1), 0.10),
    ProductDef(14, "VN-27-4K", "Vantage 27 4K Monitor", "Vantage", "Monitors", 429, 265, date(2024, 1, 1), 0.35),
    ProductDef(15, "VN-24-FHD", "Vantage 24 FHD Monitor", "Vantage", "Monitors", 179, 98, date(2023, 6, 1), 0.28),
    ProductDef(16, "VN-34-UW", "Vantage 34 Ultrawide Monitor", "Vantage", "Monitors", 649, 410, date(2024, 4, 1), 0.14),
    ProductDef(17, "LM-27-QHD", "Lumen 27 QHD 165Hz Monitor", "Lumen", "Monitors", 329, 205, date(2024, 2, 1), 0.23),
    ProductDef(18, "HX-RTX4070", "Helix RTX 4070 Graphics Card", "Helix", "Components", 599, 455, date(2024, 3, 1), 0.20),
    ProductDef(19, "HX-DDR5-32", "Helix 32GB DDR5 RAM Kit", "Helix", "Components", 119, 72, date(2023, 7, 1), 0.30),
    ProductDef(20, "HX-NV1TB", "Helix 1TB NVMe SSD", "Helix", "Components", 89, 51, date(2023, 5, 1), 0.30),
    ProductDef(21, "IN-I7-14700K", "Intel Core i7-14700K", "Intel", "Components", 389, 300, date(2023, 10, 1), 0.20),
    ProductDef(22, "VL-PSSD2", "Vault 2TB Portable SSD", "Vault", "Storage", 159, 96, date(2023, 8, 1), 0.40),
    ProductDef(23, "VL-DSK4", "Vault 4TB Desktop Drive", "Vault", "Storage", 139, 84, date(2023, 8, 1), 0.30),
    ProductDef(24, "VL-FD128", "Vault 128GB Flash Drive", "Vault", "Storage", 19, 7, date(2023, 8, 1), 0.30),
    ProductDef(25, "EW-NC1", "EchoWave Noise-Cancelling Headphones", "EchoWave", "Audio", 199, 112, date(2023, 12, 1), 0.40),
    ProductDef(26, "EW-EB2", "EchoWave Earbuds Pro", "EchoWave", "Audio", 129, 68, date(2024, 1, 1), 0.38),
    ProductDef(27, "EW-MIC1", "EchoWave Studio Mic", "EchoWave", "Audio", 149, 82, date(2024, 2, 1), 0.22),
]

FIRST_NAMES = [
    "Ava", "Liam", "Maya", "Noah", "Sofia", "Ethan", "Zoe", "Lucas", "Nora", "Owen",
    "Aria", "Milo", "Ivy", "Leo", "Ruby", "Ezra", "Lena", "Finn", "Cleo", "Jude",
    "Dara", "Nima", "Sara", "Kian", "Leila", "Arman", "Tara", "Reza", "Hana", "Sam",
]
LAST_NAMES = [
    "Carter", "Nguyen", "Rivera", "Patel", "Brooks", "Kim", "Foster", "Silva", "Hayes", "Bennett",
    "Ward", "Price", "Reed", "Lopez", "Morgan", "Chen", "Bell", "Murphy", "Cole", "Bailey",
    "Farahani", "Karimi", "Rahimi", "Ahmadi", "Sadeghi", "Moradi", "Jafari", "Nazari", "Ebrahimi", "Soltani",
]
CITIES = {
    "North": ["Northport", "Maple Ridge", "Lakeside"],
    "South": ["Southgate", "Palm Grove", "Redwood"],
    "East": ["Easton", "Harborview", "Brookfield"],
    "West": ["Westhaven", "Cedar Falls", "Summit"],
    "Central": ["Centerville", "Midtown", "Fairview"],
}
REGION_P = {"North": 0.22, "South": 0.18, "East": 0.20, "West": 0.24, "Central": 0.16}
SEGMENT_P = {"retail": 0.62, "smb": 0.24, "enterprise": 0.14}
SEGMENT_WEIGHT = {"retail": 1.0, "smb": 1.6, "enterprise": 2.6}

HOUR_WEIGHTS = np.array(
    [0.2, 0.1, 0.05, 0.05, 0.05, 0.1, 0.3, 0.6, 1.0, 1.6, 2.2, 2.4,
     2.2, 1.9, 1.7, 1.6, 1.7, 1.9, 2.1, 2.4, 2.5, 2.3, 1.6, 0.8]
)
HOUR_PROBS = HOUR_WEIGHTS / HOUR_WEIGHTS.sum()
MINUTE_PROBS = np.repeat(HOUR_PROBS, 60) / 60.0

# Refund probabilities (per ordered line item of a COMPLETED order)
BASE_ITEM_REFUND_P = {
    "Laptops": 0.022, "Monitors": 0.023, "Components": 0.018,
    "Accessories": 0.017, "Storage": 0.018, "Audio": 0.020,
}
JUNE_NOVABOOK_REFUND_P = 0.34
JUNE_OTHER_LAPTOP_REFUND_P = 0.10
JUNE_NON_LAPTOP_REFUND_P = 0.018

# Cancellation probabilities (per placed order)
JUNE_CANCEL_LAPTOP = 0.30
JUNE_CANCEL_OTHER = 0.052
BASE_CANCEL_LAPTOP = 0.060
BASE_CANCEL_OTHER = 0.042

# Monthly category deck: 2000 product slots with EXACT category proportions (variance reduction).
CATEGORY_DECK_SIZE = 2000


def _slug(name: str) -> str:
    return name.lower().replace(" ", "_").replace("-", "_").replace("'", "")


@dataclass
class GeneratedData:
    customers: list[tuple]
    products: list[tuple]
    orders: list[tuple]
    order_items: list[tuple]
    payments: list[tuple]
    refunds: list[tuple]
    website_events: list[tuple]
    support_tickets: list[tuple]

    def counts(self) -> dict[str, int]:
        return {
            "customers": len(self.customers),
            "products": len(self.products),
            "orders": len(self.orders),
            "order_items": len(self.order_items),
            "payments": len(self.payments),
            "refunds": len(self.refunds),
            "website_events": len(self.website_events),
            "support_tickets": len(self.support_tickets),
        }


def _days(start: date, end_inclusive: date) -> list[date]:
    n = (end_inclusive - start).days + 1
    return [start + timedelta(days=i) for i in range(n)]


def generate_data(seed: int = SEED) -> GeneratedData:
    rng = np.random.default_rng(seed)

    # ------------------------------------------------------------------ customers
    n_customers = 4200
    regions = list(REGION_P)
    region_p = np.array([REGION_P[r] for r in regions])
    segments = list(SEGMENT_P)
    segment_p = np.array([SEGMENT_P[s] for s in segments])

    customers: list[tuple] = []
    cust_region: list[str] = []
    cust_segment: list[str] = []
    cust_signup: list[date] = []
    cust_weight = np.empty(n_customers)
    for cid in range(1, n_customers + 1):
        first = FIRST_NAMES[int(rng.integers(len(FIRST_NAMES)))]
        last = LAST_NAMES[int(rng.integers(len(LAST_NAMES)))]
        region = str(rng.choice(regions, p=region_p))
        segment = str(rng.choice(segments, p=segment_p))
        city = CITIES[region][int(rng.integers(len(CITIES[region])))]
        if rng.random() < 0.92:
            span = (date(2024, 6, 30) - date(2022, 1, 1)).days
            signup = date(2022, 1, 1) + timedelta(days=int(rng.integers(0, span + 1)))
        else:
            span = (date(2026, 3, 31) - date(2024, 7, 1)).days
            signup = date(2024, 7, 1) + timedelta(days=int(rng.integers(0, span + 1)))
        active = bool(rng.random() < 0.95)
        email = f"{_slug(first)}.{_slug(last)}{cid}@example.com"
        customers.append((cid, f"{first} {last}", email, segment, region, city, signup, active))
        cust_region.append(region)
        cust_segment.append(segment)
        cust_signup.append(signup)
        cust_weight[cid - 1] = SEGMENT_WEIGHT[segment] * (1.0 if active else 0.25)
    cust_prob = cust_weight / cust_weight.sum()

    # ------------------------------------------------------------------- products
    products: list[tuple] = []
    for p in PRODUCTS:
        products.append((
            p.product_id, p.sku, p.name, p.category, p.brand,
            round(p.unit_price, 2), round(p.unit_cost, 2), p.launch_date, True,
        ))

    prod_ids = np.array([p.product_id for p in PRODUCTS])
    prod_index = {p.product_id: i for i, p in enumerate(PRODUCTS)}
    cats = list(CATEGORY_UNIT_WEIGHTS)
    cat_p = np.array([CATEGORY_UNIT_WEIGHTS[c] for c in cats])
    cat_products: dict[str, list[int]] = {c: [] for c in cats}
    for p in PRODUCTS:
        cat_products[p.category].append(p.product_id)

    def pick_product_in(cat: str) -> int:
        ids = cat_products[cat]
        w = np.array([PRODUCTS[prod_index[i]].weight for i in ids], dtype=float)
        return int(rng.choice(ids, p=w / w.sum()))

    deck_counts = {c: int(round(CATEGORY_DECK_SIZE * CATEGORY_UNIT_WEIGHTS[c])) for c in cats}
    deck: list[str] = []
    deck_pos = 0

    def next_category() -> str:
        nonlocal deck, deck_pos
        if deck_pos >= len(deck):
            deck = list(np.repeat(cats, [deck_counts[c] for c in cats]))
            rng.shuffle(deck)
            deck_pos = 0
        cat = deck[deck_pos]
        deck_pos += 1
        return cat

    # product popularity for browsing events (frequency proportional to unit share * weight)
    pop = np.empty(len(PRODUCTS))
    for i, p in enumerate(PRODUCTS):
        within = p.weight / sum(q.weight for q in PRODUCTS if q.category == p.category)
        pop[i] = CATEGORY_UNIT_WEIGHTS[p.category] * within
    pop_p = pop / pop.sum()

    # ---------------------------------------------------------------------- state
    orders: list[tuple] = []
    order_items: list[tuple] = []
    payments: list[tuple] = []
    refunds: list[tuple] = []
    events: list[tuple] = []
    tickets: list[tuple] = []

    next_order_id = 100001
    next_item_id = 200001
    next_payment_id = 500001
    next_refund_id = 700001
    next_event_id = 9_000_001
    next_ticket_id = 300001

    day_orders: list[list[int]] = []  # order ids per day index (for ticket linking)
    all_orders_meta: dict[int, tuple] = {}  # order_id -> (date, customer_id)
    days = _days(DATA_START, DATA_END)
    month_key = lambda d: (d.year, d.month)  # noqa: E731

    # month-level conversion noise, per device
    noise_months: dict[tuple[int, int], dict[str, float]] = {}
    for m in range(1, 13):
        for y in (2024, 2025, 2026):
            noise_months[(y, m)] = {
                dev: float(np.clip(rng.normal(1.0, 0.03), 0.9, 1.1)) for dev in DEVICES
            }

    # ------------------------------------------------------------- day-by-day sim
    for day_idx, day in enumerate(days):
        d0 = day_idx
        n = int(round(
            BASE_SESSIONS_PER_DAY
            * (1 + SESSION_TREND_PER_DAY) ** d0
            * SEASONALITY[day.month]
            * WEEKDAY_FACTOR[day.weekday()]
            * float(np.clip(rng.normal(1.0, 0.03), 0.88, 1.12))
        ))
        is_june_anomaly = day >= ANOMALY_START

        devices = rng.choice(DEVICES, size=n, p=[DEVICE_MIX[d] for d in DEVICES])
        sources = rng.choice(SOURCES, size=n, p=[SOURCE_MIX[s] for s in SOURCES])
        starts = rng.choice(24 * 60, size=n, p=MINUTE_PROBS)

        trend = 1 + CONV_TREND_PER_DAY * d0
        noise = noise_months[month_key(day)]
        conv = np.array([
            BASE_CONVERSION[dev] * SOURCE_CONV_MULT[src] * trend * noise[dev]
            * (JUNE_CONV_MULT[dev] if is_june_anomaly else 1.0)
            for dev, src in zip(devices, sources)
        ])
        u_conv = rng.random(n)
        purchase = u_conv < conv
        u_add = rng.random(n)
        u_chk = rng.random(n)
        u_pv = rng.random(n)

        add_to_cart = (~purchase) & (u_add < P_ADD_TO_CART)
        checkout_start = purchase | (add_to_cart & (u_chk < P_CHECKOUT_NON_PURCHASE))
        product_view = purchase | add_to_cart | (u_pv < P_PRODUCT_VIEW / (1 - P_ADD_TO_CART))
        browse_products = rng.choice(prod_ids, size=n, p=pop_p)
        logged_in = rng.random(n) < 0.12

        day_order_ids: list[int] = []
        for i in range(n):
            sid = f"S{day_idx:04d}{i:05d}"
            device = str(devices[i])
            source = str(sources[i])
            t = datetime.combine(day, time(0, 0)) + timedelta(minutes=float(starts[i]))
            is_purchase = bool(purchase[i])
            customer_id = int(rng.integers(1, n_customers + 1)) if logged_in[i] else None

            events.append((next_event_id, sid, customer_id, t, "page_view", None, device, source, None))
            next_event_id += 1

            if product_view[i]:
                t += timedelta(minutes=float(1 + rng.random() * 3))
                events.append((
                    next_event_id, sid, customer_id, t, "product_view",
                    int(browse_products[i]), device, source, None,
                ))
                next_event_id += 1

            if add_to_cart[i]:
                t += timedelta(minutes=float(1 + rng.random() * 3))
                events.append((
                    next_event_id, sid, customer_id, t, "add_to_cart",
                    int(browse_products[i]), device, source, None,
                ))
                next_event_id += 1

            if checkout_start[i]:
                t += timedelta(minutes=float(1 + rng.random() * 3))
                events.append((next_event_id, sid, customer_id, t, "checkout_start", None, device, source, None))
                next_event_id += 1

            if not is_purchase:
                continue

            # ---------------------------- build the order at purchase time
            t += timedelta(minutes=float(1 + rng.random() * 3))
            purchase_time = t
            # choose a customer that had signed up before the order
            chosen_idx = 0
            for _ in range(25):
                cand = int(rng.choice(n_customers, p=cust_prob))
                if cust_signup[cand] <= day:
                    chosen_idx = cand
                    break
            customer_id = chosen_idx + 1
            region = cust_region[chosen_idx]
            segment = cust_segment[chosen_idx]

            n_slots = int(rng.choice([1, 2, 3, 4], p=ITEM_COUNT_P))
            picked: dict[int, int] = {}
            for _slot in range(n_slots):
                pid = pick_product_in(next_category())
                picked[pid] = picked.get(pid, 0) + 1

            lines: list[tuple[int, int, int, float, float, float, float]] = []
            # (product_id, quantity, unit_price, unit_cost, discount, line_total)
            for pid, count in picked.items():
                prod = PRODUCTS[prod_index[pid]]
                if prod.category == "Laptops":
                    qty = 1
                else:
                    roll = rng.random()
                    if roll < 0.0005:
                        qty = 4
                    elif roll < 0.03:
                        qty = 3
                    elif roll < 0.13:
                        qty = 2
                    else:
                        qty = 1
                gross_line = round(prod.unit_price * qty, 2)
                if rng.random() < 0.30:
                    discount = round(gross_line * float(rng.uniform(0.05, 0.15)), 2)
                else:
                    discount = 0.0
                line_total = round(gross_line - discount, 2)
                lines.append((pid, qty, prod.unit_price, prod.unit_cost, discount, line_total))

            gross = round(sum(l[5] for l in lines), 2)
            shipping = 0.0 if gross >= 99 else 7.99
            has_laptop = any(PRODUCTS[prod_index[l[0]]].category == "Laptops" for l in lines)

            # channel
            if device == "mobile":
                mobile_app = rng.random() < 0.55
            elif device == "tablet":
                mobile_app = rng.random() < 0.30
            else:
                mobile_app = rng.random() < 0.04
            channel = "mobile_app" if mobile_app else "web"

            # cancellation
            if is_june_anomaly:
                p_cancel = JUNE_CANCEL_LAPTOP if has_laptop else JUNE_CANCEL_OTHER
            else:
                p_cancel = BASE_CANCEL_LAPTOP if has_laptop else BASE_CANCEL_OTHER
            cancelled = bool(rng.random() < p_cancel)
            cancel_reason = None
            if cancelled:
                if is_june_anomaly and has_laptop:
                    cancel_reason = str(rng.choice(
                        ["out_of_stock", "delivery_too_slow", "payment_failed", "changed_mind", "duplicate_order"],
                        p=[0.44, 0.24, 0.14, 0.10, 0.08],
                    ))
                elif is_june_anomaly:
                    cancel_reason = str(rng.choice(
                        ["payment_failed", "changed_mind", "delivery_too_slow", "out_of_stock", "duplicate_order"],
                        p=[0.34, 0.28, 0.16, 0.11, 0.11],
                    ))
                else:
                    cancel_reason = str(rng.choice(
                        ["changed_mind", "delivery_too_slow", "payment_failed", "out_of_stock", "duplicate_order"],
                        p=[0.40, 0.16, 0.22, 0.12, 0.10],
                    ))

            order_id = next_order_id
            next_order_id += 1
            status = "cancelled" if cancelled else "completed"
            orders.append((
                order_id, customer_id, sid, purchase_time, status, channel, device,
                region, segment, shipping, cancel_reason,
            ))
            day_order_ids.append(order_id)
            all_orders_meta[order_id] = (day, customer_id)

            for (pid, qty, unit_price, unit_cost, discount, line_total) in lines:
                order_items.append((
                    next_item_id, order_id, pid, qty,
                    round(unit_price, 2), round(unit_cost, 2), round(discount, 2), round(line_total, 2),
                ))
                next_item_id += 1

            # payment
            payment_id = next_payment_id
            next_payment_id += 1
            amount = round(gross + shipping, 2)
            if channel == "mobile_app":
                method = str(rng.choice(
                    ["apple_pay", "google_pay", "card", "paypal"], p=[0.36, 0.26, 0.28, 0.10]
                ))
            elif device == "tablet":
                method = str(rng.choice(
                    ["card", "paypal", "apple_pay", "google_pay", "bank_transfer"],
                    p=[0.48, 0.20, 0.16, 0.08, 0.08],
                ))
            else:
                method = str(rng.choice(
                    ["card", "paypal", "bank_transfer", "apple_pay", "cod"],
                    p=[0.56, 0.20, 0.10, 0.08, 0.06],
                ))

            failure_reason = None
            if not cancelled:
                pay_status = "succeeded"
                paid_at = purchase_time + timedelta(minutes=float(1 + rng.random() * 3))
            else:
                if cancel_reason == "payment_failed":
                    pay_status = "failed"
                    paid_at = None
                    if channel == "mobile_app":
                        failure_reason = str(rng.choice(["wallet_error", "card_declined", "gateway_timeout"], p=[0.55, 0.25, 0.20]))
                    else:
                        failure_reason = str(rng.choice(["card_declined", "gateway_timeout", "insufficient_funds"], p=[0.45, 0.30, 0.25]))
                elif cancel_reason == "duplicate_order":
                    pay_status = "succeeded"
                    paid_at = purchase_time + timedelta(minutes=float(1 + rng.random() * 2))
                else:
                    r = rng.random()
                    if r < 0.55:
                        pay_status = "succeeded"
                        paid_at = purchase_time + timedelta(minutes=float(1 + rng.random() * 2))
                    elif r < 0.72:
                        pay_status = "failed"
                        paid_at = None
                        failure_reason = str(rng.choice(["card_declined", "gateway_timeout", "insufficient_funds"]))
                    else:
                        pay_status = "pending"
                        paid_at = None
            payments.append((
                payment_id, order_id, paid_at, amount, method, pay_status, failure_reason,
            ))

            # purchase event (always last funnel step)
            events.append((next_event_id, sid, customer_id, purchase_time, "purchase", lines[0][0], device, source, round(gross, 2)))
            next_event_id += 1

            # ----------------------------------------------- refunds (completed only)
            if cancelled:
                continue
            for item_offset, (pid, qty, unit_price, unit_cost, discount, line_total) in enumerate(lines):
                item_row_index = len(order_items) - len(lines) + item_offset
                order_item_id = order_items[item_row_index][0]
                prod = PRODUCTS[prod_index[pid]]
                if is_june_anomaly:
                    if pid == 1:
                        p_ref = JUNE_NOVABOOK_REFUND_P
                    elif prod.category == "Laptops":
                        p_ref = JUNE_OTHER_LAPTOP_REFUND_P
                    else:
                        p_ref = JUNE_NON_LAPTOP_REFUND_P
                else:
                    p_ref = BASE_ITEM_REFUND_P[prod.category]
                if rng.random() >= p_ref:
                    continue

                if is_june_anomaly:
                    req = purchase_time + timedelta(
                        days=int(rng.integers(1, 5)), hours=int(rng.integers(0, 24)), minutes=int(rng.integers(0, 60))
                    )
                    approved_p = 0.92
                else:
                    req = purchase_time + timedelta(
                        days=int(rng.integers(2, 13)), hours=int(rng.integers(0, 24)), minutes=int(rng.integers(0, 60))
                    )
                    approved_p = 0.86
                roll = rng.random()
                if roll < approved_p:
                    ref_status = "approved"
                    refunded_at = req + timedelta(hours=float(2 + rng.random() * 36))
                elif roll < approved_p + 0.07:
                    ref_status = "pending"
                    refunded_at = None
                else:
                    ref_status = "rejected"
                    refunded_at = None

                if is_june_anomaly and prod.category == "Laptops":
                    reason = str(rng.choice(
                        ["damaged", "not_as_described", "quality_issue", "late_delivery", "wrong_item", "changed_mind", "duplicate"],
                        p=[0.40, 0.30, 0.13, 0.06, 0.05, 0.04, 0.02],
                    ))
                elif is_june_anomaly:
                    reason = str(rng.choice(
                        ["changed_mind", "late_delivery", "wrong_item", "damaged", "not_as_described", "duplicate", "quality_issue"],
                        p=[0.32, 0.20, 0.13, 0.13, 0.10, 0.06, 0.06],
                    ))
                else:
                    reason = str(rng.choice(
                        ["changed_mind", "late_delivery", "wrong_item", "damaged", "not_as_described", "duplicate", "quality_issue"],
                        p=[0.35, 0.18, 0.13, 0.13, 0.11, 0.06, 0.04],
                    ))

                if rng.random() < 0.72:
                    amount = line_total
                else:
                    amount = round(line_total * float(rng.uniform(0.35, 0.8)), 2)
                refunds.append((
                    next_refund_id, order_id, order_item_id, payment_id, req, refunded_at,
                    round(max(amount, 1.0), 2), reason, ref_status,
                ))
                next_refund_id += 1

        day_orders.append(day_order_ids)

    # ------------------------------------------------------------ support tickets
    # Session counts per day: events are emitted grouped per session and sorted by day.
    session_counts = [0] * len(days)
    last_sid = None
    for ev in events:
        sid = ev[1]
        if sid != last_sid:
            session_counts[int(sid[1:5])] += 1
            last_sid = sid

    base_cat = ["payment", "shipping", "product", "refund", "technical", "other"]
    base_cat_p = [0.16, 0.22, 0.20, 0.14, 0.17, 0.11]
    extra_cat = ["payment", "product", "shipping", "refund", "technical", "other"]
    extra_cat_p = [0.52, 0.18, 0.14, 0.10, 0.04, 0.02]

    recent_order_ids: list[int] = []
    rolling_window = 30
    for day_idx, day in enumerate(days):
        recent_order_ids.extend(day_orders[day_idx])
        if day_idx - rolling_window >= 0:
            old = set(day_orders[day_idx - rolling_window])
            recent_order_ids = [oid for oid in recent_order_ids if oid not in old]

        ns = session_counts[day_idx]
        is_june_anomaly = day >= ANOMALY_START
        base_n = int(rng.poisson(ns * 0.020))
        extra_n = int(rng.poisson(ns * 0.014)) if is_june_anomaly else 0
        for j in range(base_n + extra_n):
            is_extra = j >= base_n
            if is_extra:
                category = str(rng.choice(extra_cat, p=extra_cat_p))
            else:
                category = str(rng.choice(base_cat, p=base_cat_p))
            created = datetime.combine(day, time(0, 0)) + timedelta(
                minutes=float(rng.choice(24 * 60, p=MINUTE_PROBS))
            )
            customer_id = int(rng.integers(1, n_customers + 1))
            order_id = None
            if recent_order_ids and rng.random() < (0.55 if is_extra else 0.30):
                order_id = int(rng.choice(recent_order_ids))
                customer_id = all_orders_meta[order_id][1]
            if category == "payment":
                priority = str(rng.choice(["high", "urgent", "medium", "low"], p=[0.46, 0.16, 0.32, 0.06]))
            elif category == "refund":
                priority = str(rng.choice(["high", "medium", "low"], p=[0.34, 0.52, 0.14]))
            else:
                priority = str(rng.choice(["low", "medium", "high", "urgent"], p=[0.33, 0.47, 0.17, 0.03]))
            if is_june_anomaly and is_extra:
                status = str(rng.choice(["open", "pending", "resolved", "closed"], p=[0.30, 0.18, 0.38, 0.14]))
            else:
                status = str(rng.choice(["open", "pending", "resolved", "closed"], p=[0.16, 0.11, 0.45, 0.28]))
            fr = float(np.clip(rng.lognormal(mean=math.log(42), sigma=0.8), 2, 2400))
            if status in ("resolved", "closed"):
                sat = int(np.clip(round(rng.normal(3.8 if not is_extra else 3.3, 0.9)), 1, 5))
            else:
                sat = None
            tickets.append((
                next_ticket_id, customer_id, order_id, created, category, priority,
                status, int(fr), sat,
            ))
            next_ticket_id += 1

    return GeneratedData(
        customers=customers,
        products=products,
        orders=orders,
        order_items=order_items,
        payments=payments,
        refunds=refunds,
        website_events=events,
        support_tickets=tickets,
    )

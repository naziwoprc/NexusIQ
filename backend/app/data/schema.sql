-- NexusIQ analytics warehouse (synthetic TechStore data)
-- The 8 tables below are the ONLY tables exposed to agents and the read-only DB role.

DROP TABLE IF EXISTS support_tickets CASCADE;
DROP TABLE IF EXISTS website_events CASCADE;
DROP TABLE IF EXISTS refunds CASCADE;
DROP TABLE IF EXISTS payments CASCADE;
DROP TABLE IF EXISTS order_items CASCADE;
DROP TABLE IF EXISTS orders CASCADE;
DROP TABLE IF EXISTS products CASCADE;
DROP TABLE IF EXISTS customers CASCADE;

CREATE TABLE customers (
    customer_id   INTEGER PRIMARY KEY,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL,
    segment       TEXT NOT NULL CHECK (segment IN ('retail', 'smb', 'enterprise')),
    region        TEXT NOT NULL CHECK (region IN ('North', 'South', 'East', 'West', 'Central')),
    city          TEXT NOT NULL,
    signup_date   DATE NOT NULL,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE products (
    product_id    INTEGER PRIMARY KEY,
    sku           TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    brand         TEXT NOT NULL,
    unit_price    NUMERIC(10, 2) NOT NULL CHECK (unit_price > 0),
    unit_cost     NUMERIC(10, 2) NOT NULL CHECK (unit_cost > 0),
    launch_date   DATE NOT NULL,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE orders (
    order_id       BIGINT PRIMARY KEY,
    customer_id    INTEGER NOT NULL REFERENCES customers (customer_id),
    session_id     TEXT,
    order_date     TIMESTAMPTZ NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('completed', 'cancelled')),
    channel        TEXT NOT NULL CHECK (channel IN ('web', 'mobile_app')),
    device         TEXT NOT NULL CHECK (device IN ('desktop', 'mobile', 'tablet')),
    region         TEXT NOT NULL,
    segment        TEXT NOT NULL,
    shipping_cost  NUMERIC(10, 2) NOT NULL DEFAULT 0,
    cancel_reason  TEXT
);
CREATE INDEX orders_date_idx ON orders (order_date);
CREATE INDEX orders_status_idx ON orders (status);
CREATE INDEX orders_customer_idx ON orders (customer_id);

CREATE TABLE order_items (
    order_item_id  BIGINT PRIMARY KEY,
    order_id       BIGINT NOT NULL REFERENCES orders (order_id),
    product_id     INTEGER NOT NULL REFERENCES products (product_id),
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price     NUMERIC(10, 2) NOT NULL,          -- selling price at the time of sale
    unit_cost      NUMERIC(10, 2) NOT NULL,          -- cost at the time of sale (historical COGS)
    discount       NUMERIC(10, 2) NOT NULL DEFAULT 0,
    line_total     NUMERIC(12, 2) NOT NULL           -- quantity * unit_price - discount
);
CREATE INDEX order_items_order_idx ON order_items (order_id);
CREATE INDEX order_items_product_idx ON order_items (product_id);

CREATE TABLE payments (
    payment_id      BIGINT PRIMARY KEY,
    order_id        BIGINT NOT NULL REFERENCES orders (order_id),
    paid_at         TIMESTAMPTZ,
    amount          NUMERIC(12, 2) NOT NULL,
    method          TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('succeeded', 'failed', 'pending')),
    failure_reason  TEXT
);
CREATE INDEX payments_order_idx ON payments (order_id);

CREATE TABLE refunds (
    refund_id      BIGINT PRIMARY KEY,
    order_id       BIGINT NOT NULL REFERENCES orders (order_id),
    order_item_id  BIGINT NOT NULL REFERENCES order_items (order_item_id),
    payment_id     BIGINT REFERENCES payments (payment_id),
    requested_at   TIMESTAMPTZ NOT NULL,
    refunded_at    TIMESTAMPTZ,
    amount         NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    reason         TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('approved', 'pending', 'rejected'))
);
CREATE INDEX refunds_order_idx ON refunds (order_id);
CREATE INDEX refunds_refunded_idx ON refunds (refunded_at);
CREATE INDEX refunds_item_idx ON refunds (order_item_id);

CREATE TABLE website_events (
    event_id      BIGINT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    customer_id   INTEGER REFERENCES customers (customer_id),
    occurred_at   TIMESTAMPTZ NOT NULL,
    event_type    TEXT NOT NULL CHECK (
        event_type IN ('page_view', 'product_view', 'add_to_cart', 'checkout_start', 'purchase')
    ),
    product_id    INTEGER REFERENCES products (product_id),
    device        TEXT NOT NULL,
    source        TEXT NOT NULL,
    revenue       NUMERIC(12, 2)
);
CREATE INDEX events_time_idx ON website_events (occurred_at);
CREATE INDEX events_session_idx ON website_events (session_id);
CREATE INDEX events_type_idx ON website_events (event_type);

CREATE TABLE support_tickets (
    ticket_id              BIGINT PRIMARY KEY,
    customer_id            INTEGER REFERENCES customers (customer_id),
    order_id               BIGINT REFERENCES orders (order_id),
    created_at             TIMESTAMPTZ NOT NULL,
    category               TEXT NOT NULL,
    priority               TEXT NOT NULL,
    status                 TEXT NOT NULL,
    first_response_minutes INTEGER NOT NULL,
    satisfaction_score     INTEGER
);
CREATE INDEX tickets_created_idx ON support_tickets (created_at);

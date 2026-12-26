"""Static SQL guard: AST validation, table/column/function allowlists and row limiting.

Every SQL statement produced by an agent (LLM or deterministic) passes through
`validate_sql()` before it can reach PostgreSQL. The executor additionally uses
a read-only role, a read-only transaction and a statement timeout.

Rules
-----
* exactly one statement, and it must be a SELECT / UNION / INTERSECT / EXCEPT
* no DML/DDL anywhere (including inside CTEs), no SELECT INTO, no row locks
* only the 8 warehouse tables (plus CTEs / derived tables) may be referenced
* only allowlisted columns per table (PII columns full_name and email are excluded)
* explicit columns only (no ``SELECT *``; ``COUNT(*)`` is allowed)
* only allowlisted functions (no pg_sleep, pg_read_file, dblink, ...)
* the statement is wrapped in ``SELECT * FROM (<sql>) AS _guarded_q LIMIT max_rows + 1``
"""
from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify

MAX_SQL_LENGTH = 20_000
DEFAULT_MAX_ROWS = 500

# Columns exposed to agents. full_name and email are deliberately NOT allowlisted.
ALLOWED_COLUMNS: dict[str, frozenset[str]] = {
    "customers": frozenset({"customer_id", "segment", "region", "city", "signup_date", "is_active"}),
    "products": frozenset({"product_id", "sku", "name", "category", "brand", "unit_price", "unit_cost", "launch_date", "is_active"}),
    "orders": frozenset({"order_id", "customer_id", "session_id", "order_date", "status", "channel", "device", "region", "segment", "shipping_cost", "cancel_reason"}),
    "order_items": frozenset({"order_item_id", "order_id", "product_id", "quantity", "unit_price", "unit_cost", "discount", "line_total"}),
    "payments": frozenset({"payment_id", "order_id", "paid_at", "amount", "method", "status", "failure_reason"}),
    "refunds": frozenset({"refund_id", "order_id", "order_item_id", "payment_id", "requested_at", "refunded_at", "amount", "reason", "status"}),
    "website_events": frozenset({"event_id", "session_id", "customer_id", "occurred_at", "event_type", "product_id", "device", "source", "revenue"}),
    "support_tickets": frozenset({"ticket_id", "customer_id", "order_id", "created_at", "category", "priority", "status", "first_response_minutes", "satisfaction_score"}),
}

# Types are only used by sqlglot's qualifier for column resolution / validation.
_QUALIFY_TYPES: dict[str, dict[str, str]] = {
    "customers": {
        "customer_id": "INT", "segment": "TEXT", "region": "TEXT", "city": "TEXT",
        "signup_date": "DATE", "is_active": "BOOLEAN",
    },
    "products": {
        "product_id": "INT", "sku": "TEXT", "name": "TEXT", "category": "TEXT", "brand": "TEXT",
        "unit_price": "DECIMAL", "unit_cost": "DECIMAL", "launch_date": "DATE", "is_active": "BOOLEAN",
    },
    "orders": {
        "order_id": "BIGINT", "customer_id": "INT", "session_id": "TEXT", "order_date": "TIMESTAMPTZ",
        "status": "TEXT", "channel": "TEXT", "device": "TEXT", "region": "TEXT", "segment": "TEXT",
        "shipping_cost": "DECIMAL", "cancel_reason": "TEXT",
    },
    "order_items": {
        "order_item_id": "BIGINT", "order_id": "BIGINT", "product_id": "INT", "quantity": "INT",
        "unit_price": "DECIMAL", "unit_cost": "DECIMAL", "discount": "DECIMAL", "line_total": "DECIMAL",
    },
    "payments": {
        "payment_id": "BIGINT", "order_id": "BIGINT", "paid_at": "TIMESTAMPTZ", "amount": "DECIMAL",
        "method": "TEXT", "status": "TEXT", "failure_reason": "TEXT",
    },
    "refunds": {
        "refund_id": "BIGINT", "order_id": "BIGINT", "order_item_id": "BIGINT", "payment_id": "BIGINT",
        "requested_at": "TIMESTAMPTZ", "refunded_at": "TIMESTAMPTZ", "amount": "DECIMAL",
        "reason": "TEXT", "status": "TEXT",
    },
    "website_events": {
        "event_id": "BIGINT", "session_id": "TEXT", "customer_id": "INT", "occurred_at": "TIMESTAMPTZ",
        "event_type": "TEXT", "product_id": "INT", "device": "TEXT", "source": "TEXT", "revenue": "DECIMAL",
    },
    "support_tickets": {
        "ticket_id": "BIGINT", "customer_id": "INT", "order_id": "BIGINT", "created_at": "TIMESTAMPTZ",
        "category": "TEXT", "priority": "TEXT", "status": "TEXT",
        "first_response_minutes": "INT", "satisfaction_score": "INT",
    },
}

ALLOWED_FUNCTIONS: frozenset[str] = frozenset({
    # aggregates
    "SUM", "COUNT", "AVG", "MIN", "MAX", "ARRAY_AGG", "GROUP_CONCAT",
    "STDDEV", "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VAR_POP", "VAR_SAMP",
    "PERCENTILE_CONT", "PERCENTILE_DISC", "MEDIAN",
    # window
    "ROW_NUMBER", "RANK", "DENSE_RANK", "NTILE", "LAG", "LEAD", "FIRST_VALUE", "LAST_VALUE",
    # scalar / date / conditional
    "ROUND", "COALESCE", "NULLIF", "ABS", "LOWER", "UPPER", "LENGTH", "SUBSTRING", "TRIM",
    "CONCAT", "GREATEST", "LEAST", "FLOOR", "CEIL", "SQRT", "CAST", "CASE", "IF",
    "TIMESTAMP_TRUNC", "EXTRACT", "TIME_TO_STR", "DATE_ADD", "DATE_SUB", "DATE_DIFF",
})

_ALLOWED_ANONYMOUS: frozenset[str] = frozenset()

_FORBIDDEN_CLASS_NAMES: frozenset[str] = frozenset({
    "Insert", "Update", "Delete", "Create", "Drop", "Alter", "AlterTable", "Command", "Merge",
    "TruncateTable", "Grant", "Revoke", "Transaction", "Commit", "Rollback", "Set", "SetItem",
    "Use", "Copy", "LoadData", "Analyze", "Explain", "Pragma", "Kill", "Attach", "Detach",
    "Install", "Refresh", "Describe", "Fetch", "Into", "Lock", "LockingProperty",
})

_ALLOWED_ROOT_NAMES = frozenset({"Select", "Union", "Intersect", "Except"})
_ALL_COLUMNS: frozenset[str] = frozenset().union(*ALLOWED_COLUMNS.values())


class GuardError(ValueError):
    """Raised when a SQL statement is rejected by the static guard."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class GuardResult:
    original_sql: str
    normalized_sql: str
    guarded_sql: str
    tables: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    max_rows: int = DEFAULT_MAX_ROWS


def _is_operator(node: exp.Expression) -> bool:
    """Arithmetic/comparison/boolean operators are not function calls."""
    return isinstance(node, (exp.Binary, exp.Unary, exp.Connector, exp.Predicate))


def _function_name(node: exp.Func) -> str | None:
    if isinstance(node, exp.Anonymous):
        return (node.name or "").upper()
    return (node.sql_name() or "").upper()


def _is_cte_reference(table: exp.Table, cte_names: set[str]) -> bool:
    return not table.db and not table.catalog and table.name.lower() in cte_names


def validate_sql(
    sql: str,
    *,
    max_rows: int = DEFAULT_MAX_ROWS,
    allowed_tables: dict[str, frozenset[str]] | None = None,
) -> GuardResult:
    """Validate ``sql`` and return the guarded (row-limited) statement."""
    allowed = allowed_tables or ALLOWED_COLUMNS
    if not isinstance(sql, str) or not sql.strip():
        raise GuardError("empty_sql", "SQL query is empty.")
    raw = sql.strip()
    if len(raw) > MAX_SQL_LENGTH:
        raise GuardError("sql_too_long", f"SQL query exceeds {MAX_SQL_LENGTH} characters.")

    try:
        parsed = [stmt for stmt in sqlglot.parse(raw, read="postgres") if stmt is not None]
    except ParseError as exc:
        raise GuardError("parse_error", f"Could not parse SQL: {exc}") from exc
    if len(parsed) != 1:
        raise GuardError("multiple_statements", "Exactly one SQL statement is allowed.")
    ast = parsed[0]
    root_name = type(ast).__name__
    if root_name not in _ALLOWED_ROOT_NAMES:
        raise GuardError("not_select", f"Only SELECT queries are allowed (got {root_name}).")

    # ---------------------------------------------------------------- forbidden nodes
    for node in ast.walk():
        name = type(node).__name__
        if name in _FORBIDDEN_CLASS_NAMES:
            raise GuardError("forbidden_statement", f"Forbidden SQL construct: {name}.")
        if isinstance(node, exp.Select):
            if node.args.get("into") is not None:
                raise GuardError("forbidden_statement", "SELECT INTO is not allowed.")
            if node.args.get("locks"):
                raise GuardError("forbidden_statement", "Row locking clauses (FOR UPDATE/SHARE) are not allowed.")
        if isinstance(node, exp.Table) and node.args.get("sample") is not None:
            raise GuardError("forbidden_statement", "TABLESAMPLE is not allowed.")

    # Stars are forbidden except inside COUNT(*)
    for star in ast.find_all(exp.Star):
        parent = star.parent
        if isinstance(parent, exp.Count) and parent.this is star:
            continue
        raise GuardError(
            "star_not_allowed",
            "SELECT * / table.* is not allowed; list the columns explicitly (COUNT(*) is allowed).",
        )

    # ----------------------------------------------------------------------- tables
    cte_names = {cte.alias_or_name.lower() for cte in ast.find_all(exp.CTE) if cte.alias_or_name}
    referenced_tables: set[str] = set()
    for table in ast.find_all(exp.Table):
        if _is_cte_reference(table, cte_names):
            continue
        if not isinstance(table.this, exp.Identifier):
            raise GuardError("forbidden_table", "Table-valued functions are not allowed in FROM.")
        if table.catalog:
            raise GuardError("forbidden_table", f"Catalog-qualified table not allowed: {table.sql(dialect='postgres')}.")
        if table.db and table.db.lower() != "public":
            raise GuardError("forbidden_table", f"Schema '{table.db}' is not accessible; only public warehouse tables are allowed.")
        name = table.name.lower()
        if name not in allowed:
            raise GuardError("forbidden_table", f"Table '{table.name}' is not in the allowlist.")
        referenced_tables.add(name)
    if not referenced_tables:
        raise GuardError("forbidden_table", "The query must reference at least one warehouse table.")

    # ----------------------------------------------------------------------- functions
    functions: set[str] = set()
    for node in ast.walk():
        if not isinstance(node, exp.Func) or _is_operator(node):
            continue
        fname = _function_name(node)
        if fname is None:
            continue
        if isinstance(node, exp.Anonymous):
            if fname not in _ALLOWED_ANONYMOUS:
                raise GuardError("forbidden_function", f"Function '{fname}' is not allowed.")
        elif fname not in ALLOWED_FUNCTIONS:
            raise GuardError("forbidden_function", f"Function '{fname}' is not allowed.")
        functions.add(fname)

    # ------------------------------------------------- qualify: resolve & validate columns
    schema = {t: dict(cols) for t, cols in _QUALIFY_TYPES.items() if t in allowed}
    try:
        qualified = qualify(
            ast.copy(),
            schema=schema,
            dialect="postgres",
            validate_qualify_columns=True,
            infer_schema=True,
        )
    except OptimizeError as exc:
        msg = str(exc)
        if "Unknown column" in msg or "could not be resolved" in msg or "Ambiguous" in msg:
            raise GuardError("forbidden_column", f"Column validation failed: {msg}") from exc
        raise GuardError("invalid_sql", f"SQL could not be validated: {msg}") from exc
    except GuardError:
        raise
    except Exception as exc:  # sqlglot can raise other optimizer errors on odd SQL
        raise GuardError("invalid_sql", f"SQL could not be validated: {exc}") from exc

    # Whole-row / composite references. After qualification, `SELECT c FROM customers c` and
    # `SELECT c AS c FROM customers c` become an exp.TableColumn — the table alias used as a
    # value — which PostgreSQL expands to the whole row (including full_name / email). The
    # exp.Column loop below never sees that node, so reject it explicitly.
    if qualified.find(exp.TableColumn) is not None:
        raise GuardError(
            "whole_row_not_allowed",
            "Whole-row references (a table alias used as a value) are not allowed; select explicit columns.",
        )
    if qualified.find(exp.Dot) is not None:
        raise GuardError(
            "whole_row_not_allowed",
            "Composite field access such as (alias).column is not allowed; select explicit columns.",
        )

    # Resolve every column against the FROM/JOIN sources of its own SELECT scope.
    # A subquery/CTE alias may legitimately shadow a base-table alias (e.g. ``r`` for the
    # refunds subquery vs ``refunds r`` inside it), so a global alias map would be wrong.
    def scope_sources(select: exp.Select) -> dict[str, tuple[str, str]]:
        sources: dict[str, tuple[str, str]] = {}
        items: list[exp.Expression | None] = []
        from_ = select.args.get("from_")
        if isinstance(from_, exp.From):
            items.append(from_.this)
        for join in select.args.get("joins") or []:
            items.append(join.this)
        for src in items:
            if isinstance(src, exp.Table) and src.alias_or_name:
                alias = src.alias_or_name.lower()
                if _is_cte_reference(src, cte_names):
                    sources[alias] = ("derived", alias)
                elif src.name.lower() in allowed:
                    sources[alias] = ("base", src.name.lower())
            elif isinstance(src, exp.Subquery) and src.alias:
                sources[src.alias.lower()] = ("derived", src.alias.lower())
        return sources

    def lookup(alias: str, col_node: exp.Column) -> tuple[str, str] | None:
        node: exp.Expression | None = col_node
        while node is not None:
            select = node.find_ancestor(exp.Select)
            if select is None:
                break
            found = scope_sources(select).get(alias)
            if found is not None:
                return found
            node = select.parent
        return None

    output_aliases = {a.alias.lower() for a in qualified.find_all(exp.Alias) if a.alias}
    referenced_columns: set[str] = set()
    for col in qualified.find_all(exp.Column):
        cname = col.name.lower()
        if cname == "*":
            raise GuardError("star_not_allowed", "Wildcard columns are not allowed.")
        tbl = col.table.lower()
        if tbl:
            resolved = lookup(tbl, col)
            if resolved is None:
                raise GuardError("forbidden_column", f"Unknown table alias in column '{table_column(col)}'.")
            kind, real = resolved
            if kind == "base":
                if cname not in allowed.get(real, frozenset()):
                    raise GuardError(
                        "forbidden_column",
                        f"Column '{table_column(col)}' is not in the allowlist.",
                    )
                referenced_columns.add(f"{real}.{cname}")
            else:
                referenced_columns.add(cname)
        else:
            # Unqualified columns left after qualification are GROUP BY / ORDER BY aliases or
            # columns that resolve to a single allowlisted table.
            if cname not in _ALL_COLUMNS and cname not in output_aliases:
                raise GuardError("forbidden_column", f"Column '{cname}' is not in the allowlist.")
            referenced_columns.add(cname)

    normalized = ast.sql(dialect="postgres")
    cleaned = normalized.rstrip().rstrip(";").rstrip()
    guarded = f"SELECT * FROM ({cleaned}) AS _guarded_q LIMIT {int(max_rows) + 1}"
    return GuardResult(
        original_sql=raw,
        normalized_sql=normalized,
        guarded_sql=guarded,
        tables=sorted(referenced_tables),
        columns=sorted(referenced_columns),
        functions=sorted(functions),
        max_rows=max_rows,
    )


def table_column(col: exp.Column) -> str:
    return f"{col.table}.{col.name}" if col.table else col.name

"""
Tools Claude can call during a conversation. Everything routes through
MondayClient, which hits the live API - there is no cached/hardcoded copy
of the CSVs anywhere in this repo. If someone edits a monday.com board,
the next query reflects it (subject to the short cache TTL in config.py).
"""

from app import config
from app.monday_client import MondayClient, MondayError
from app.data_cleaning import clean_item, parse_number, is_null

_client = MondayClient()

# monday column types we treat as numeric / date when auto-cleaning.
# Anything else falls back to text cleaning.
NUMERIC_TYPES = {"numbers", "numeric"}
DATE_TYPES = {"date"}


def _resolve_board(board_name: str) -> tuple[str, dict]:
    board_id = _client.find_board_id(board_name)
    if not board_id:
        raise MondayError(
            f"No board matching '{board_name}' found in this workspace. "
            f"Available boards: {[b['name'] for b in _client.list_boards()]}"
        )
    schema = _client.get_board_schema(board_id)
    return board_id, schema


def _rows_from_items(items: list, schema: dict) -> list[dict]:
    col_types = {c["title"]: c["type"] for c in schema["columns"]}
    numeric_fields = {t for t, ty in col_types.items() if ty in NUMERIC_TYPES}
    date_fields = {t for t, ty in col_types.items() if ty in DATE_TYPES}
    col_id_to_title = {c["id"]: c["title"] for c in schema["columns"]}

    rows = []
    for item in items:
        raw = {"Name": item["name"]}
        for cv in item["column_values"]:
            title = col_id_to_title.get(cv["id"])
            if title:
                raw[title] = cv["text"]
        rows.append(clean_item(raw, numeric_fields, date_fields))
    return rows


def list_boards() -> dict:
    boards = _client.list_boards()
    return {"boards": [b["name"] for b in boards]}


def get_board_schema(board_name: str) -> dict:
    _, schema = _resolve_board(board_name)
    return {
        "board": schema["name"],
        "columns": [{"title": c["title"], "type": c["type"]} for c in schema["columns"]],
    }


def get_board_data(board_name: str, filters: dict = None, limit: int = 300) -> dict:
    """filters: {column_title: substring_to_match}, case-insensitive,
    applied after cleaning. Returns up to `limit` matching rows plus a
    count of how many rows had at least one unparseable field."""
    board_id, schema = _resolve_board(board_name)
    items = _client.get_board_items(board_id)
    rows = _rows_from_items(items, schema)

    if filters:
        def matches(row):
            for col, needle in filters.items():
                val = row.get(col)
                if val is None or needle.lower() not in str(val).lower():
                    return False
            return True
        rows = [r for r in rows if matches(r)]

    flagged = sum(1 for r in rows if r.get("_quality_flags"))
    return {
        "board": schema["name"],
        "row_count": len(rows),
        "rows_with_data_issues": flagged,
        "rows": rows[:limit],
        "truncated": len(rows) > limit,
    }


def compute_aggregate(board_name: str, group_by: str, metric_column: str,
                       agg: str = "sum", filters: dict = None) -> dict:
    """agg: sum | count | avg. Skips null/unparseable values rather than
    treating them as zero - a blank 'Amount Receivable' cell almost never
    means the receivable is actually zero, it means nobody filled it in."""
    data = get_board_data(board_name, filters=filters, limit=100000)
    rows = data["rows"]

    buckets: dict[str, list] = {}
    skipped = 0
    for row in rows:
        key = row.get(group_by)
        key = key if key is not None else "(blank)"
        val = row.get(metric_column)
        if agg != "count" and (val is None or is_null(val)):
            skipped += 1
            continue
        buckets.setdefault(key, []).append(val)

    results = {}
    for key, vals in buckets.items():
        if agg == "sum":
            results[key] = sum(v for v in vals if isinstance(v, (int, float)))
        elif agg == "avg":
            nums = [v for v in vals if isinstance(v, (int, float))]
            results[key] = (sum(nums) / len(nums)) if nums else None
        elif agg == "count":
            results[key] = len(vals)
        else:
            raise ValueError(f"unknown agg '{agg}'")

    return {
        "board": data["board"],
        "group_by": group_by,
        "metric": metric_column,
        "aggregation": agg,
        "results": results,
        "rows_skipped_missing_value": skipped,
        "total_rows_considered": len(rows),
    }


TOOL_SCHEMAS = [
    {
        "name": "list_boards",
        "description": "List all monday.com boards visible to this integration.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_board_schema",
        "description": "Get the column names and types for a board. Call this before "
                        "get_board_data or compute_aggregate if you don't already know "
                        "the exact column titles - they must match exactly.",
        "input_schema": {
            "type": "object",
            "properties": {
                "board_name": {"type": "string", "description": "Full or partial board name, e.g. 'Work Order' or 'Deal funnel'"}
            },
            "required": ["board_name"],
        },
    },
    {
        "name": "get_board_data",
        "description": "Fetch cleaned rows from a board, optionally filtered by column values "
                        "(substring match). Use this to inspect records or answer questions "
                        "that need row-level detail rather than an aggregate.",
        "input_schema": {
            "type": "object",
            "properties": {
                "board_name": {"type": "string"},
                "filters": {
                    "type": "object",
                    "description": "Map of column title to substring to filter on, e.g. {\"Sector\": \"Mining\"}",
                },
                "limit": {"type": "integer", "description": "Max rows to return, default 300"},
            },
            "required": ["board_name"],
        },
    },
    {
        "name": "compute_aggregate",
        "description": "Group rows by a column and sum/count/average another column. Use this "
                        "for anything involving totals, breakdowns by sector/status/stage, or "
                        "averages - don't try to sum rows yourself from get_board_data output.",
        "input_schema": {
            "type": "object",
            "properties": {
                "board_name": {"type": "string"},
                "group_by": {"type": "string", "description": "Column title to group by, e.g. 'Sector' or 'Deal Stage'"},
                "metric_column": {"type": "string", "description": "Column title to aggregate, e.g. 'Masked Deal value'"},
                "agg": {"type": "string", "enum": ["sum", "count", "avg"]},
                "filters": {
                    "type": "object",
                    "description": "Optional map of column title to substring to filter rows before aggregating",
                },
            },
            "required": ["board_name", "group_by", "metric_column", "agg"],
        },
    },
]

DISPATCH = {
    "list_boards": lambda **kw: list_boards(),
    "get_board_schema": lambda **kw: get_board_schema(**kw),
    "get_board_data": lambda **kw: get_board_data(**kw),
    "compute_aggregate": lambda **kw: compute_aggregate(**kw),
}

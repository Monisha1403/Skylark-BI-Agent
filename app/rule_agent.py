"""
Rule-based replacement for the Claude-driven agent. No LLM call anywhere
in this file - intent detection is keyword/regex matching, entity
resolution (which column, which filter value) is done by matching the
question's words against the board's *live* schema and distinct column
values, not against anything hardcoded from the sample CSVs.

This trades conversational flexibility for zero inference cost and fully
predictable behaviour - reasonable given no LLM API budget. See
DECISION_LOG.md for the reasoning.
"""

import re
from app import config
from app.monday_client import MondayError
from app import tools

# keyword hints used to pick a target board and a column within it.
# these are *hints* the resolver searches for inside real column titles -
# they are not assumed to be the titles themselves, so small naming
# differences on a re-imported board still resolve correctly.
BOARD_KEYWORDS = {
    "deal": ["deal", "pipeline", "funnel", "prospect", "closure", "sales"],
    "work_order": ["work order", "billing", "invoice", "receivable",
                   "collection", "execution", "delivery", "po/loi", "wo "],
}

SYNONYMS = {
    "deal": {
        "metrics": {
            "value": ["deal value"],
            "pipeline value": ["deal value"],
        },
        "categories": {
            "sector": ["sector"],
            "stage": ["deal stage"],
            "status": ["deal status"],
            "probability": ["closure probability"],
            "product": ["product deal"],
            "owner": ["owner code"],
        },
    },
    "work_order": {
        "metrics": {
            "receivable": ["amount receivable"],
            "billed": ["billed value"],
            "collected": ["collected amount"],
            "to be billed": ["amount to be billed"],
            "quantity": ["quantity by ops"],
        },
        "categories": {
            "sector": ["sector"],
            "execution status": ["execution status"],
            "invoice status": ["invoice status"],
            "billing status": ["billing status"],
            "collection status": ["collection status"],
            "nature of work": ["nature of work"],
            "type of work": ["type of work"],
        },
    },
}

AGG_COUNT_TRIGGERS = ["how many", "number of", "count of", "count"]
AGG_AVG_TRIGGERS = ["average", "avg "]
AGG_SUM_TRIGGERS = ["total", "sum", "how much"]
LEADERSHIP_TRIGGERS = ["leadership update", "leadership summary", "founder update",
                       "summary for the founders", "give me an update", "brief me",
                       "how's the pipeline", "how is the pipeline", "pipeline health",
                       "business overview", "status update"]


def _board_name_for(kind: str) -> str:
    return config.DEAL_FUNNEL_BOARD_NAME if kind == "deal" else config.WORK_ORDER_BOARD_NAME


def _detect_board(q: str) -> str:
    scores = {k: sum(1 for kw in kws if kw in q) for k, kws in BOARD_KEYWORDS.items()}
    if scores["deal"] == scores["work_order"] == 0:
        return None
    return max(scores, key=scores.get)


def _resolve_column(schema_columns: list, hints: list) -> str | None:
    titles = [c["title"] for c in schema_columns]
    for hint in hints:
        for title in titles:
            if hint in title.lower():
                return title
    return None


def _find_metric(q: str, board_kind: str, schema_columns: list) -> str | None:
    for key, hints in SYNONYMS[board_kind]["metrics"].items():
        if key in q:
            col = _resolve_column(schema_columns, hints)
            if col:
                return col
    return None


def _find_group_by(q: str, board_kind: str, schema_columns: list) -> str | None:
    m = re.search(r"by ([a-z /]+)", q)
    candidates = [m.group(1).strip()] if m else []
    for key in SYNONYMS[board_kind]["categories"]:
        if key in q:
            candidates.append(key)
    for cand in candidates:
        for key, hints in SYNONYMS[board_kind]["categories"].items():
            if key in cand or cand in key:
                col = _resolve_column(schema_columns, hints)
                if col:
                    return col
    return None


def _find_filters(q: str, board_kind: str, schema_columns: list, board_name: str) -> dict:
    """Checks each known categorical column's *actual* distinct values
    (pulled live) against words in the question, so 'mining' only
    matches if 'Mining' is a real value in that column right now."""
    filters = {}
    for key, hints in SYNONYMS[board_kind]["categories"].items():
        col = _resolve_column(schema_columns, hints)
        if not col:
            continue
        try:
            data = tools.get_board_data(board_name, limit=100000)
        except MondayError:
            continue
        distinct_vals = {row.get(col) for row in data["rows"] if row.get(col)}
        for val in distinct_vals:
            if val and val.lower() in q:
                filters[col] = val
    return filters


def _format_number(n):
    if n is None:
        return "n/a"
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return f"{n:,.2f}" if isinstance(n, float) else f"{n:,}"


def _aggregate_reply(q: str, board_kind: str) -> str:
    board_name = _board_name_for(board_kind)
    try:
        schema = tools.get_board_schema(board_name)
    except MondayError as e:
        return f"Couldn't reach monday.com: {e}"

    columns = schema["columns"]
    metric = _find_metric(q, board_kind, columns)
    group_by = _find_group_by(q, board_kind, columns)
    filters = _find_filters(q, board_kind, columns, board_name)

    if "how many" in q or "number of" in q or "count of" in q:
        agg = "count"
    elif any(t in q for t in AGG_AVG_TRIGGERS):
        agg = "avg"
    else:
        agg = "sum"

    if agg != "count" and not metric:
        known = ", ".join(SYNONYMS[board_kind]["metrics"].keys())
        return (f"I can total things up on the {schema['board']} board, but I couldn't tell "
                f"which number you mean. I recognise these: {known}. Try rephrasing with one "
                f"of those, e.g. \"total receivable by sector\".")

    if not group_by:
        # no explicit grouping - aggregate everything into one bucket
        result = tools.compute_aggregate(
            board_name, group_by="Name", metric_column=metric or (columns[0]["title"]),
            agg=agg, filters=filters or None,
        )
        # collapse per-row grouping into a single total since no real group_by was given
        total = sum(v for v in result["results"].values() if isinstance(v, (int, float)))
        line = f"**{agg.title()} of {metric or 'matching rows'}** on {schema['board']}: {_format_number(total)}"
        if filters:
            line += f" (filtered to {filters})"
        if result["rows_skipped_missing_value"]:
            pct = result["rows_skipped_missing_value"] / max(result["total_rows_considered"], 1) * 100
            line += f"\n\n{result['rows_skipped_missing_value']} of {result['total_rows_considered']} rows had no usable value for this field and were left out ({pct:.0f}%)"
            if pct > 5:
                line += " - worth treating this total as a floor, not the exact number."
        return line

    result = tools.compute_aggregate(board_name, group_by=group_by,
                                      metric_column=metric or "Name", agg=agg,
                                      filters=filters or None)
    lines = [f"**{agg.title()} of {metric or 'rows'} by {group_by}** on {schema['board']}:"]
    for key, val in sorted(result["results"].items(), key=lambda kv: (kv[1] is None, -(kv[1] or 0)) if agg != "count" else (-(kv[1] or 0),)):
        lines.append(f"- {key}: {_format_number(val)}")
    if result["rows_skipped_missing_value"]:
        pct = result["rows_skipped_missing_value"] / max(result["total_rows_considered"], 1) * 100
        lines.append(f"\n{result['rows_skipped_missing_value']} rows had no usable value and were excluded ({pct:.0f}%).")
    return "\n".join(lines)


def _leadership_update() -> str:
    sections = ["**Leadership update**\n"]

    try:
        deal_schema = tools.get_board_schema(_board_name_for("deal"))
        stage_col = _resolve_column(deal_schema["columns"], SYNONYMS["deal"]["categories"]["stage"])
        value_col = _resolve_column(deal_schema["columns"], SYNONYMS["deal"]["metrics"]["value"])
        sector_col = _resolve_column(deal_schema["columns"], SYNONYMS["deal"]["categories"]["sector"])

        if stage_col and value_col:
            by_stage = tools.compute_aggregate(_board_name_for("deal"), stage_col, value_col, "sum")
            total_pipeline = sum(v for v in by_stage["results"].values() if isinstance(v, (int, float)))
            sections.append(f"**Pipeline** - total tracked value: {_format_number(total_pipeline)}")
            top_stages = sorted(by_stage["results"].items(), key=lambda kv: -(kv[1] or 0))[:5]
            for stage, val in top_stages:
                sections.append(f"- {stage}: {_format_number(val)}")
            if by_stage["rows_skipped_missing_value"]:
                sections.append(f"  ({by_stage['rows_skipped_missing_value']} deals had no usable value figure, excluded)")

        if sector_col and value_col:
            by_sector = tools.compute_aggregate(_board_name_for("deal"), sector_col, value_col, "sum")
            sections.append("\n**Pipeline by sector**")
            for sector, val in sorted(by_sector["results"].items(), key=lambda kv: -(kv[1] or 0))[:6]:
                sections.append(f"- {sector}: {_format_number(val)}")
    except MondayError as e:
        sections.append(f"(Couldn't pull deal pipeline data: {e})")

    try:
        wo_schema = tools.get_board_schema(_board_name_for("work_order"))
        receivable_col = _resolve_column(wo_schema["columns"], SYNONYMS["work_order"]["metrics"]["receivable"])
        billing_status_col = _resolve_column(wo_schema["columns"], SYNONYMS["work_order"]["categories"]["billing status"])

        if receivable_col and billing_status_col:
            by_billing = tools.compute_aggregate(_board_name_for("work_order"), billing_status_col, receivable_col, "sum")
            sections.append("\n**Receivables by billing status**")
            for status, val in sorted(by_billing["results"].items(), key=lambda kv: -(kv[1] or 0)):
                sections.append(f"- {status}: {_format_number(val)}")
            if by_billing["rows_skipped_missing_value"]:
                pct = by_billing["rows_skipped_missing_value"] / max(by_billing["total_rows_considered"], 1) * 100
                sections.append(f"\n{by_billing['rows_skipped_missing_value']} work order rows ({pct:.0f}%) had no usable receivable figure and are excluded from the totals above.")
    except MondayError as e:
        sections.append(f"(Couldn't pull work order data: {e})")

    return "\n".join(sections)


HELP_TEXT = (
    "I can answer questions about the Deal Funnel and Work Order boards. Some things "
    "that work well:\n"
    "- \"total deal value by stage\"\n"
    "- \"how many deals are open in the mining sector\"\n"
    "- \"total amount receivable by billing status\"\n"
    "- \"give me a leadership update\"\n"
    "- \"what columns are on the work order board\"\n"
    "I'm rule-based, not a language model, so I do best with questions that mention "
    "a number/total and, optionally, a sector, stage, or status by name."
)


class RuleAgent:
    """Same .run(messages) interface as the LLM-backed Agent, so main.py
    doesn't need to know which one it's talking to."""

    def run(self, messages: list[dict]) -> tuple[str, list[dict]]:
        if not messages or messages[-1]["role"] != "user":
            return HELP_TEXT, messages
        raw = messages[-1]["content"]
        q = raw.lower().strip()
        reply = self._answer(q)
        messages = list(messages) + [{"role": "assistant", "content": reply}]
        return reply, messages

    def _answer(self, q: str) -> str:
        if any(t in q for t in LEADERSHIP_TRIGGERS):
            return _leadership_update()

        if "what board" in q or "which board" in q or "list board" in q:
            try:
                return "Boards available: " + ", ".join(tools.list_boards()["boards"])
            except MondayError as e:
                return f"Couldn't reach monday.com: {e}"

        if "column" in q or "field" in q or "schema" in q:
            board_kind = _detect_board(q) or "work_order"
            try:
                schema = tools.get_board_schema(_board_name_for(board_kind))
                cols = ", ".join(c["title"] for c in schema["columns"])
                return f"Columns on {schema['board']}: {cols}"
            except MondayError as e:
                return f"Couldn't reach monday.com: {e}"

        if any(t in q for t in AGG_SUM_TRIGGERS + AGG_AVG_TRIGGERS + AGG_COUNT_TRIGGERS):
            board_kind = _detect_board(q)
            if not board_kind:
                return ("Which board should I look at - the deal pipeline or the work "
                        "order/billing data? Mention 'deal' or 'work order' and I'll run it.")
            return _aggregate_reply(q, board_kind)

        board_kind = _detect_board(q)
        if board_kind:
            board_name = _board_name_for(board_kind)
            try:
                schema = tools.get_board_schema(board_name)
                filters = _find_filters(q, board_kind, schema["columns"], board_name)
                data = tools.get_board_data(board_name, filters=filters or None, limit=15)
                if data["row_count"] == 0:
                    return f"No rows on {schema['board']} matched that. Try being more specific about the sector, stage, or status."
                lines = [f"{data['row_count']} matching rows on {schema['board']}" + (f" (showing {min(15, data['row_count'])})" if data["row_count"] > 15 else "") + ":"]
                for row in data["rows"]:
                    name = row.get("Name", "(unnamed)")
                    lines.append(f"- {name}")
                return "\n".join(lines)
            except MondayError as e:
                return f"Couldn't reach monday.com: {e}"

        return HELP_TEXT

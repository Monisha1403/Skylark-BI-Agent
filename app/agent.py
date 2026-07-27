import json
import anthropic
from app import config
from app.tools import TOOL_SCHEMAS, DISPATCH
from app.monday_client import MondayError

SYSTEM_PROMPT = """You are a business intelligence assistant for Skylark Drones, \
built on top of two live monday.com boards: a Work Order board (project \
execution, billing, and collections) and a Deal Funnel board (sales pipeline).

Rules you follow:
- Always pull data through the tools. Never invent numbers, deal names, or \
statuses - if a tool call comes back empty or you're not sure a filter \
matched anything real, say so.
- Column titles must match exactly what get_board_schema returns. If a \
question mentions something like "revenue" or "pipeline value" that isn't \
a literal column name, check the schema first and pick the closest real \
column rather than guessing at spelling.
- This data is genuinely messy - blank cells, inconsistent status casing, \
mixed date formats. compute_aggregate already skips unparseable values \
instead of treating them as zero, and will tell you how many rows it \
skipped. Mention that skip count to the user when it's non-trivial (say, \
more than ~5% of rows), so they know a total is a lower bound, not exact.
- If a question is genuinely ambiguous (e.g. "this quarter" with no year, \
or "pipeline" when there are several stage-like columns), ask one \
clarifying question rather than picking an interpretation silently.
- When asked for a "leadership update" or "summary for the founders", \
write it as something a person could paste into a Monday morning email: \
short, numbers up front, plain sentences, no more than a handful of bullet \
points per section. Don't pad it with generic filler.
- Be direct. Founders asking these questions want the answer and the \
caveat, not a five-paragraph report.
"""


class Agent:
    def __init__(self):
        self.client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    def run(self, messages: list[dict]) -> tuple[str, list[dict]]:
        """messages is the running conversation in Anthropic's format.
        Returns (assistant_text, updated_messages)."""
        working = list(messages)

        for _ in range(6):  # cap tool-call rounds so a bad loop can't run forever
            response = self.client.messages.create(
                model=config.CLAUDE_MODEL,
                max_tokens=1500,
                system=SYSTEM_PROMPT,
                tools=TOOL_SCHEMAS,
                messages=working,
            )

            working.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                text = "".join(b.text for b in response.content if b.type == "text")
                return text, working

            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                tool_results.append(self._call_tool(block))

            working.append({"role": "user", "content": tool_results})

        return ("I'm going back and forth on tool calls without landing on an answer - "
                "try rephrasing the question, it's probably too broad."), working

    def _call_tool(self, block) -> dict:
        fn = DISPATCH.get(block.name)
        if not fn:
            return {"type": "tool_result", "tool_use_id": block.id,
                     "content": f"Unknown tool: {block.name}", "is_error": True}
        try:
            result = fn(**block.input)
            return {"type": "tool_result", "tool_use_id": block.id,
                     "content": json.dumps(result, default=str)}
        except MondayError as e:
            return {"type": "tool_result", "tool_use_id": block.id,
                     "content": f"monday.com error: {e}", "is_error": True}
        except Exception as e:
            return {"type": "tool_result", "tool_use_id": block.id,
                     "content": f"Tool error: {e}", "is_error": True}

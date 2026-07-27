# Skylark BI Agent

A conversational agent that answers business questions by querying two live
monday.com boards (Work Orders and Deal Funnel) directly through the API.
Built for the Skylark Drones technical assignment.

## What it does

You ask something like "how's the pipeline looking for the mining sector"
or "what's our total receivable that's overdue for collection", and the
agent:

1. Figures out which board(s) the question needs
2. Checks the board's actual column structure (it doesn't assume column
   names match some spec doc - it asks monday.com)
3. Pulls the relevant rows, cleans them (dates, blanks, inconsistent text)
4. Aggregates or filters as needed
5. Answers in plain language, and flags it if a chunk of the data was too
   messy to use in the total

No CSV data is stored anywhere in this repo. Every answer is generated
from a live API call at query time.

## Architecture

```
app/
  main.py          FastAPI app, /chat endpoint, serves the frontend
  rule_agent.py    Default query engine - no LLM, regex/keyword intent
                    matching resolved against the live board schema
  agent.py         Alternative Claude tool-use loop (not wired in by
                    default - see "Two agent implementations" below)
  tools.py         Query functions both agents call into (schema + dispatch)
  monday_client.py GraphQL wrapper for monday.com's API, read-only
  data_cleaning.py Date/number/text normalization for messy sheet data
static/
  index.html       Single-page chat UI, no framework
```

### Two agent implementations

There are two interchangeable "brains" behind the same `/chat` endpoint,
both calling the same `tools.py` functions:

- **`rule_agent.py` (what `main.py` uses by default).** Keyword/regex
  intent detection - "total", "how many", "by <column>" - with entity
  resolution done by matching question text against the board's actual
  column titles and actual distinct values (e.g. it only treats "mining"
  as a sector filter if "Mining" is a real value in the Sector column
  right now). No API key beyond monday.com's needed to run this.

- **`agent.py` (optional).** Same tool set, but a Claude model decides
  which tools to call and writes the final answer, which handles
  phrasing the rule engine won't (typos, indirect phrasing, follow-up
  questions that reference earlier context). Needs `ANTHROPIC_API_KEY`.
  To switch to it, change the import in `main.py`:
  ```python
  from app.agent import Agent
  agent = Agent()
  ```
  and add `anthropic` back to `requirements.txt`.

Why rule-based by default: it needed to run without a paid API key, and
for the query patterns this assignment actually asks about (totals,
breakdowns by sector/stage/status, leadership summaries) fixed intent
patterns cover the ground well and never hallucinate a number - the
aggregation math never touches the LLM in either implementation anyway,
so the main thing an LLM adds here is handling looser phrasing. See
`DECISION_LOG.md` for the full reasoning and what the rule engine can't
handle.

Request flow (rule-based): browser -> `/chat` -> `RuleAgent.run()` ->
intent + entity matching against live schema -> `tools.py` functions ->
monday.com API -> formatted reply.

Session state (conversation history) is kept in memory, keyed by a
session id the frontend generates on first message. That's fine for a
single-process prototype; see the decision log for what changes if this
needs to survive a restart or run behind multiple workers.

## Setting up monday.com

1. Import the two CSVs as separate boards in your workspace. Column types
   matter more than exact names - use Date columns for dates and Numbers
   columns for anything the agent needs to sum, otherwise it'll fall back
   to treating them as text and aggregation won't work.
2. Get an API token: your avatar (top right) -> **Developers** -> **My
   Access Tokens**. Use a token scoped to `me:read` if your plan gives you
   that option - this integration never writes to your boards.
3. If your board names in monday.com don't contain "Work Order" and
   "Deal funnel" somewhere in them, set `WORK_ORDER_BOARD_NAME` and
   `DEAL_FUNNEL_BOARD_NAME` in your `.env` to whatever they're actually
   called (matching is substring/case-insensitive so it doesn't need to
   be exact).

## Running locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# fill in MONDAY_API_TOKEN - that's the only one the default rule-based
# agent needs. Leave ANTHROPIC_API_KEY blank unless you've switched to agent.py.
export $(cat .env | xargs)   # or use python-dotenv / your shell's way of loading .env
uvicorn app.main:app --reload
```

Open `http://localhost:8000`.

## Deploying (Render)

1. Push this repo to GitHub.
2. In Render: New -> Web Service -> connect the repo. It'll pick up
   `render.yaml` automatically.
3. Add `MONDAY_API_TOKEN` as an environment variable in the Render
   dashboard (not in the repo - `render.yaml` deliberately leaves it as
   `sync: false` so it's not written to git). Add `ANTHROPIC_API_KEY` too
   only if you've switched to the Claude-backed agent.
4. Deploy. Render gives you a public URL once the build finishes.

## Known limitations

- **The rule-based agent only understands the phrasings it's built to
  recognise** (see `rule_agent.py`'s `HELP_TEXT` for examples). It
  doesn't do multi-turn context ("...and for renewables?" won't inherit
  the previous question's metric) and it doesn't handle typos or very
  indirect phrasing. It'll fall back to a help message rather than guess
  wrong. If this needs to feel more conversational, swap in `agent.py`.
- In-memory sessions mean a server restart clears every open
  conversation. Fine for a demo, not for production.
- The agent trusts monday.com's `text` representation of each column
  value rather than parsing the raw JSON for every column type (status,
  dropdown, etc.) individually. This covers the boards in this
  assignment but a more exotic column type (formula columns, mirror
  columns) may come through as blank - `get_board_schema` will still
  show it exists, so the agent can tell the user it's not readable
  rather than making something up.
- No write access, no automations, no webhooks - purely read + answer.

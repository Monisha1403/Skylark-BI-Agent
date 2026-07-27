# Decision Log

## Rule-based query engine instead of an LLM

Originally built this with Claude doing tool selection and answer
writing (still in the repo as `app/agent.py`). Switched the default over
to a rule-based engine (`app/rule_agent.py`) because I didn't have a
funded API key for testing, and I'd rather ship something that actually
runs end-to-end than a Claude-dependent version I can't verify works.

This is not a pure downgrade. The aggregation math never went through
the LLM in either version - `compute_aggregate` was always plain Python,
specifically because I didn't trust an LLM to sum a few hundred rows
correctly. What the rule engine gives up is *loose phrasing* - it
matches keywords and regex patterns against the live schema and live
distinct values (so "mining" only matches if "Mining" is a real value in
that board's Sector column right now, not a hardcoded guess), but it
won't parse something like "you know, the drone survey stuff up north" -
it needs a question shaped roughly like "total X by Y" or "how many
deals are open in Z".

Both implementations share `tools.py`, `monday_client.py`, and
`data_cleaning.py`, so switching between them is a one-line change in
`main.py` - see the README's "Two agent implementations" section. If
Anthropic credits become available, that's the natural next step rather
than a rewrite.

## Assumptions

- **Read-only is a hard requirement, not just a default.** The brief says
  read-only, so the monday.com client has no mutation queries in it at
  all - not "write disabled by a flag," actually absent. Easier to trust
  and easier to hand to someone else's client data.

- **Board names, not board IDs, are the source of truth for config.**
  IDs differ per workspace and per import, so hardcoding one would break
  the moment this got re-imported for grading. The client resolves board
  IDs at runtime via substring match on name. Trade-off: if someone names
  two boards similarly ("Work Orders" and "Work Orders - Archive") this
  could grab the wrong one silently. Given the scope of this assignment I
  accepted that risk rather than building a disambiguation UI for two
  boards.

- **Column titles have to match exactly for the aggregation tools, but
  the agent is told to check the schema first.** I didn't build fuzzy
  column matching (e.g. "revenue" auto-mapping to "Amount Receivable
  (Masked)") because that's exactly the kind of silent guess that goes
  wrong on messy business data - better for the agent to look at the
  real column list and pick, or ask, than for me to bake in a mapping
  that's wrong for a different sheet.

- **Blank ≠ zero.** A lot of the numeric columns in the Work Order sheet
  have blank cells (e.g. "Amount to be billed" reading 0 next to a
  billing status of "Not billed yet"). I treated blank/unparseable cells
  as missing, not zero, and had `compute_aggregate` report how many rows
  it skipped so a total doesn't quietly understate reality. This was the
  single biggest data-quality decision in the project - the alternative
  (defaulting to 0) would make every "total receivable" answer wrong in
  a way that's invisible to whoever's reading it.

## Trade-offs

- **In-memory session state instead of a database.** For a 6-hour
  prototype, adding Postgres/Redis for conversation history is time
  spent on infrastructure instead of the actual BI logic. Cost: state
  doesn't survive a restart, and it won't work correctly with more than
  one server process (Render's free tier runs one instance, so this is a
  non-issue for the hosted demo specifically).

- **Claude does the aggregation math via a dedicated tool, not by eyeballing
  raw rows.** Early on I considered just handing Claude a cleaned table
  and letting it reason over it in text. I moved the actual sum/count/avg
  logic into `compute_aggregate` in Python instead, because LLMs are
  unreliable at exact arithmetic over more than a handful of rows, and
  getting a receivables total wrong is the kind of mistake a founder
  would notice immediately. The agent still gets `get_board_data` for
  cases where it genuinely needs to look at individual rows (e.g. "show
  me the deals stuck in negotiation").

- **No fuzzy/semantic search over deal or work order names.** "How's
  Sakura doing" would need to match the literal "Sakura" value in
  filters. I didn't build embedding-based matching for this - substring
  matching on monday's own text values covers the sample data, and
  going further felt like scope creep for the time given.

- **One system prompt, no separate query classifier.** I considered
  building an explicit intent-classification step before the agent
  loop (e.g. "this is a pipeline question" vs "this is a billing
  question") but decided Claude's native tool selection already handles
  that - adding a classifier on top mostly adds a place for things to go
  wrong without adding capability.

## What I'd do differently with more time

- Add column-type-aware parsing for monday's richer column types
  (status, dropdown, mirror, formula) instead of relying on the `text`
  field monday returns for everything - it works for the boards in this
  assignment but formula/mirror columns can come through empty in `text`
  even when they have a value.
- Persist conversation history (even just SQLite) so a demo survives a
  cold start on Render's free tier, which sleeps after inactivity.
- Add a lightweight eval set - a fixed list of question/expected-answer
  pairs run against a known board state - so changes to the cleaning or
  aggregation logic can be checked for regressions instead of manually
  re-testing by chatting.
- Build actual disambiguation when a board-name search matches more than
  one board, rather than silently taking the first match.

## How I interpreted "prepare data for leadership updates"

I read this as: the agent should be able to produce something a founder
could paste directly into a Monday-morning update email or Slack post,
not a dashboard or export file. In practice this is the same agent, same
tools, just a different instruction in the system prompt for how to
format the response when someone asks for a "leadership update" or
"summary for the founders" - numbers first, a handful of short bullet
points per section, and no filler paragraphs. I didn't build a separate
scheduled/automated report generator (e.g. a weekly cron job that posts
to Slack) - that felt like a different, larger feature than what "help
prepare data" implied, and the conversational path covers the stated
need: someone asks for the update, on demand, and gets something
copy-pasteable back.

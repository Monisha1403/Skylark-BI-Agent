"""
Thin wrapper around monday.com's GraphQL v2 API.

Everything here is read-only on purpose - the assignment only needs read
access, and giving the agent write scope on a real client's boards is a
bad idea regardless. Board structure (columns, types) is pulled at runtime
so this doesn't break the moment someone renames a column or adds one.
"""

import time
import requests
from app import config


class MondayError(Exception):
    pass


class MondayClient:
    def __init__(self, token: str = None):
        self.token = token or config.MONDAY_API_TOKEN
        self._board_cache = {}
        self._items_cache = {}

    def _post(self, query: str, variables: dict = None) -> dict:
        if not self.token:
            raise MondayError("No monday.com API token configured")

        resp = requests.post(
            config.MONDAY_API_URL,
            json={"query": query, "variables": variables or {}},
            headers={
                "Authorization": self.token,
                "Content-Type": "application/json",
                "API-Version": "2024-10",
            },
            timeout=30,
        )

        if resp.status_code == 401:
            raise MondayError("monday.com rejected the API token (401). It may have expired or been regenerated.")
        if resp.status_code == 429:
            raise MondayError("Hit monday.com's rate limit. Try again in a moment.")
        resp.raise_for_status()

        payload = resp.json()
        if "errors" in payload:
            raise MondayError(f"monday.com API error: {payload['errors']}")
        return payload["data"]

    def list_boards(self) -> list[dict]:
        query = """
        query {
          boards (limit: 50) {
            id
            name
          }
        }
        """
        return self._post(query)["boards"]

    def find_board_id(self, name_fragment: str) -> str | None:
        """Case-insensitive substring match, since board names in practice
        rarely match exactly what someone typed in a spec doc."""
        boards = self.list_boards()
        needle = name_fragment.lower()
        for b in boards:
            if needle in b["name"].lower():
                return b["id"]
        return None

    def get_board_schema(self, board_id: str) -> dict:
        cache_key = f"schema:{board_id}"
        cached = self._board_cache.get(cache_key)
        if cached and time.time() - cached["ts"] < config.CACHE_TTL_SECONDS:
            return cached["data"]

        query = """
        query ($boardId: [ID!]) {
          boards (ids: $boardId) {
            id
            name
            columns {
              id
              title
              type
            }
          }
        }
        """
        data = self._post(query, {"boardId": [board_id]})
        board = data["boards"][0]
        self._board_cache[cache_key] = {"ts": time.time(), "data": board}
        return board

    def get_board_items(self, board_id: str, limit: int = 500) -> list[dict]:
        """Pulls all items on a board with their column values, following
        cursor pagination. monday caps items_page at 500 per call."""
        cache_key = f"items:{board_id}"
        cached = self._items_cache.get(cache_key)
        if cached and time.time() - cached["ts"] < config.CACHE_TTL_SECONDS:
            return cached["data"]

        items = []
        cursor = None
        query = """
        query ($boardId: ID!, $cursor: String) {
          boards (ids: [$boardId]) {
            items_page (limit: 100, cursor: $cursor) {
              cursor
              items {
                id
                name
                column_values {
                  id
                  text
                  value
                  type
                }
              }
            }
          }
        }
        """
        while True:
            data = self._post(query, {"boardId": board_id, "cursor": cursor})
            page = data["boards"][0]["items_page"]
            items.extend(page["items"])
            cursor = page.get("cursor")
            if not cursor or len(items) >= limit:
                break

        self._items_cache[cache_key] = {"ts": time.time(), "data": items}
        return items

import os
from dotenv import load_dotenv

# Load variables from .env
load_dotenv()

MONDAY_API_TOKEN = os.getenv("MONDAY_API_TOKEN", "")
MONDAY_API_URL = "https://api.monday.com/v2"

# Optional - ignored by rule_agent
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-6")

WORK_ORDER_BOARD_NAME = os.getenv(
    "WORK_ORDER_BOARD_NAME",
    "Work_Order_Tracker Data"
)

DEAL_FUNNEL_BOARD_NAME = os.getenv(
    "DEAL_FUNNEL_BOARD_NAME",
    "Deal funnel Data"
)

CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "180"))

print("MONDAY TOKEN LOADED:", "YES" if MONDAY_API_TOKEN else "NO")
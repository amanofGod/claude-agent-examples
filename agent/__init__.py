import logging
import sys

# Default logging setup — callers can override via logging.basicConfig()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stderr,
)

# Suppress noisy HTTP client logs
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logging.getLogger("openai._base_client").setLevel(logging.WARNING)

from .compactor import Compactor
from .context import ContextBuilder
from .loop import AgentLoop
from .memory import MemoryStore
from .runner import AgentRunner
from .skills import SkillsLoader
from .telemetry import TokenTracker

__all__ = [
    "AgentLoop",
    "AgentRunner",
    "Compactor",
    "ContextBuilder",
    "MemoryStore",
    "SkillsLoader",
    "TokenTracker",
]

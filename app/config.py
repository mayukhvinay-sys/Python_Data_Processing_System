"""Central configuration. Every value can be overridden with an environment variable."""
import os

DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./data_processing.db")
MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "10"))
MAX_UPLOAD_BYTES: int = MAX_UPLOAD_MB * 1024 * 1024
ALLOWED_EXTENSIONS: tuple[str, ...] = (".csv", ".xlsx", ".xlsm")

# Business rules for validation
MIN_ORDER_YEAR: int = 2000
MAX_QUANTITY: int = 1_000_000
MAX_UNIT_PRICE: float = 10_000_000.0
MAX_GAP_SPAN: int = int(os.getenv("MAX_GAP_SPAN", "50"))  # a jump bigger than this starts a new ID series

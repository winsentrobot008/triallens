import os
import tempfile
from pathlib import Path

TEST_DATA = Path(tempfile.mkdtemp(prefix="triallens-tests-"))
os.environ.setdefault("TRIALLENS_DATA_DIR", str(TEST_DATA))
os.environ.setdefault("TRIALLENS_DB_PATH", str(TEST_DATA / "default.sqlite3"))
os.environ.setdefault("TRIALLENS_COOKIE_SECRET", "test-cookie-secret")
os.environ.setdefault("DEEPSEEK_API_KEY", "test-llm-key")

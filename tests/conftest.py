import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

from generate_data import generate  # noqa: E402

from warehouse.pipeline import run_pipeline  # noqa: E402


@pytest.fixture(scope="session")
def raw_dir(tmp_path_factory) -> Path:
    """Freshly generated raw exports (same seed as the committed sample)."""
    out = tmp_path_factory.mktemp("raw")
    generate(out)
    return out


@pytest.fixture(scope="session")
def injected(raw_dir) -> dict:
    return json.loads((raw_dir / "_injected_issues.json").read_text())


@pytest.fixture(scope="session")
def full_db(raw_dir, tmp_path_factory):
    """A warehouse built with one full load of all exports."""
    db = tmp_path_factory.mktemp("db") / "full.db"
    result = run_pipeline(db, raw_dir, "full")
    return db, result

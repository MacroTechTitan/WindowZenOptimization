"""Test package. Keeps every persisted file (notes, audit trail, quarantine,
saved prior states) out of the real user's data folder."""
import os

os.environ["WINDOWZEN_DATA_DIR"] = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".scratch", "test-data")

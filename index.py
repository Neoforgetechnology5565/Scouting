"""Vercel entry point (auto-detected at the repo root): serves the same FastAPI app for every path."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app.main import app  # noqa: E402,F401

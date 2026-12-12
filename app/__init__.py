"""NeoForge Technologies scouting platform."""
from pathlib import Path

try:  # read settings from a .env file in the project folder (real environment variables win)
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv is optional
    pass

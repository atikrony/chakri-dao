"""Vercel entrypoint: the whole site (API + pages) as one WSGI app. Logic lives in chakrikhuji/."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chakrikhuji.wsgi import app  # noqa: E402,F401  (Vercel looks for a top-level "app")

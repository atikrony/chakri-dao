"""Vercel entrypoint: the whole site (API + pages) as one WSGI app. Logic lives in chakridao/."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chakridao.wsgi import app as _site  # noqa: E402


def app(environ, start_response):
    """WSGI entrypoint Vercel calls for every request."""
    return _site(environ, start_response)

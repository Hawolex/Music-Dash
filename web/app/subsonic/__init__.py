"""Subsonic / OpenSubsonic API for music apps (Substreamer and the like).

Mounted at /rest by main.py. See router.py for the dispatch and credentials.py
for how a client signs in with an app password generated on the profile page.
"""
from .router import router

__all__ = ["router"]

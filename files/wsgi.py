"""Gunicorn entry point for the VITAL AI Flask application."""
from server import app

# WSGI is the production entry point and must only issue secure cookies.
app.config["SESSION_COOKIE_SECURE"] = True

__all__ = ["app"]

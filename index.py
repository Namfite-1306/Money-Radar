"""Vercel entrypoint (WSGI). Local development uses app.py, which is not uploaded (see .vercelignore)."""
from cloud.wsgi import application

app = application

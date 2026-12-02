"""Serve the built React app from FastAPI (same origin as the API)."""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

# Vite puts a content hash in every file name under assets/, so a file's
# content never changes: browsers may keep it for a year without asking again.
IMMUTABLE = "public, max-age=31536000, immutable"


class HashedAssets(StaticFiles):
    """StaticFiles whose found files (200 and 304) get the long cache header."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = IMMUTABLE
        return response


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    """Serve `dist` at "/". Returns False (and serves nothing) if not built.

    Must be called after all API routers are registered, so API routes win.
    """
    index = dist / "index.html"
    if not index.is_file():
        return False

    dist = dist.resolve()

    # Hashed JS/CSS/images: cached for a year (see HashedAssets).
    if (dist / "assets").is_dir():
        app.mount("/assets", HashedAssets(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        # Unknown API paths must stay JSON 404s, not return the HTML page.
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")

        # Top-level files from public/ (favicon etc.), never outside dist.
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate)

        # index.html must not be cached, so a new deploy is picked up at once.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return True

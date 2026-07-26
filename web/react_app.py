"""Same-origin static serving for the incrementally migrated React frontend."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from web.settings import WebSettings


def install_react_app(app: FastAPI, settings: WebSettings) -> None:
    """Mount compiled assets and a collision-safe ``/app/*`` SPA fallback."""

    dist_dir = Path(settings.react_dist_dir)
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount(
            "/app/assets",
            StaticFiles(directory=assets_dir),
            name="react-assets",
        )

    @app.get("/app", include_in_schema=False)
    @app.get("/app/{react_path:path}", include_in_schema=False)
    def react_entry(request: Request, react_path: str = ""):
        if request.state.context.user_id is None:
            return_target = "/app" + (f"/{react_path}" if react_path else "")
            return RedirectResponse(
                url=f"/?{urlencode({'next': return_target})}",
                status_code=303,
            )
        if react_path == "assets" or react_path.startswith("assets/"):
            raise HTTPException(status_code=404)

        index_path = dist_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(
                status_code=503,
                detail="The React frontend build is unavailable.",
            )
        return FileResponse(
            index_path,
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

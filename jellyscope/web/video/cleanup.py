"""The clean-up page: /video/cleanup, and its two buttons (keep, do not keep).

Part of the "Movies & series" section (web/video/). Only for the administrator: whoever manages the library decides
what goes and what stays. What is on it is computed by jellyscope/cleanup.py.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ... import cleanup
from ..base import _context, _flash, require_admin, templates

router = APIRouter()

PAGE = "/video/cleanup"
# The page's own period, apart from the one the statistics share (cleanup.PERIODS).
SESSION_KEY = "cleanup_days"
SHOW_KEY = "cleanup_show"
PERIOD_LABELS = {30: "30 days", 60: "60 days", 90: "90 days", 365: "1 year"}
SHOW_LABELS = {cleanup.PLAYED: "Already played", cleanup.NEVER: "Never played", cleanup.ALL: "All#titles"}


def _choice(request: Request, key: str, asked: Any, choices: tuple, default: Any) -> Any:
    """The asked choice, else the remembered one, else the default. An asked one is remembered."""
    if asked in choices:
        request.session[key] = asked
        return asked
    remembered = request.session.get(key)
    return remembered if remembered in choices else default


@router.get(PAGE, response_class=HTMLResponse)
def cleanup_page(request: Request, days: int | None = None, show: str = "", account: dict[str, Any] = Depends(require_admin)):
    """What could go. Both choices are remembered, so they hold after a button of the page too."""
    days = _choice(request, SESSION_KEY, days, cleanup.PERIODS, cleanup.DEFAULT_PERIOD)
    show = _choice(request, SHOW_KEY, show, cleanup.SHOWS, cleanup.DEFAULT_SHOW)
    return templates.TemplateResponse(request, "video/cleanup.html", _context(
        request, account, quiet_days=days, quiet_periods=[(p, PERIOD_LABELS[p]) for p in cleanup.PERIODS],
        show=show, shows=list(SHOW_LABELS.items()), cleanup=cleanup.overview(days, show)))


@router.post(f"{PAGE}/keep")
def cleanup_keep(request: Request, title_key: str = Form(""), account: dict[str, Any] = Depends(require_admin)):
    if not cleanup.keep(title_key):
        _flash(request, "This title is no longer in the library.", "error")
    return RedirectResponse(PAGE, status_code=303)


@router.post(f"{PAGE}/release")
def cleanup_release(title_key: str = Form(""), account: dict[str, Any] = Depends(require_admin)):
    cleanup.release(title_key)
    return RedirectResponse(PAGE, status_code=303)

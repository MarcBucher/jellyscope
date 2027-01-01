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
PERIOD_LABELS = {30: "30 days", 60: "60 days", 90: "90 days", 365: "1 year"}


@router.get(PAGE, response_class=HTMLResponse)
def cleanup_page(request: Request, days: int | None = None, account: dict[str, Any] = Depends(require_admin)):
    """What could go. The chosen period is remembered, so it holds after a button of the page too."""
    if days in cleanup.PERIODS:
        request.session[SESSION_KEY] = days
    else:
        remembered = request.session.get(SESSION_KEY)
        days = remembered if remembered in cleanup.PERIODS else cleanup.DEFAULT_PERIOD
    return templates.TemplateResponse(request, "video/cleanup.html", _context(
        request, account, quiet_days=days, quiet_periods=[(p, PERIOD_LABELS[p]) for p in cleanup.PERIODS],
        cleanup=cleanup.overview(days)))


@router.post(f"{PAGE}/keep")
def cleanup_keep(request: Request, title_key: str = Form(""), account: dict[str, Any] = Depends(require_admin)):
    if not cleanup.keep(title_key):
        _flash(request, "This title is no longer in the library.", "error")
    return RedirectResponse(PAGE, status_code=303)


@router.post(f"{PAGE}/release")
def cleanup_release(title_key: str = Form(""), account: dict[str, Any] = Depends(require_admin)):
    cleanup.release(title_key)
    return RedirectResponse(PAGE, status_code=303)

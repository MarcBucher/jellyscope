"""Cleaning up: what in the library could go, and what the administrator has decided to keep.

Insights show what nobody watches; this page is for working through it. Three groups, a title in one of them only:

* **finished seasons** - somebody has watched every episode and nobody is on the way through them any more,
* **unused movies** - nobody played them in the period,
* **unused seasons** - the same of a whole season: one episode played takes it out.

Jellyscope deletes nothing, in Jellyfin nor in the apps: a row links to Radarr, Sonarr and Seerr (app_links.py),
where the deleting happens. What it does remember is "keep this one" - otherwise the same titles would come back
every time and the list could never be worked through.

"Nobody" is nobody Jellyscope has a record of: what was watched before its history starts, it does not know.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from . import app_links, db, dialect, stats
from .arr import sonarr
from .insights import INSIGHT_ROWS, MIN_PLAY_SECONDS, NEW_ITEM_GRACE_DAYS
from .stats import _bounds

# How long nothing may have happened, in days. Apart from the period of the other pages: a week without a play is an
# ordinary week, no reason to delete anything.
PERIODS = (30, 60, 90, 365)
DEFAULT_PERIOD = 60

# Which titles: somebody played them once, nobody has yet, or both. Whoever asked for a title may not have got round to
# it, so one that has been played is the better candidate and the page starts with those.
PLAYED, NEVER, ALL = "played", "never", "all"
SHOWS = (PLAYED, NEVER, ALL)
DEFAULT_SHOW = PLAYED

# From what part of its length an episode counts as watched to the end. The credits run over the rest.
FINISHED_SHARE = 0.85

MOVIE, SEASON, ITEM = "movie", "season", "item"


def movie_key(movie: dict[str, Any]) -> str:
    """What a movie is kept under: its TMDB id, as Radarr replacing the file makes another item of it in Jellyfin."""
    return f"{MOVIE}:{movie['tmdb_id']}" if movie["tmdb_id"] else f"{ITEM}:{movie['id']}"


def season_key(series_id: Any, season: Any) -> str:
    return f"{SEASON}:{series_id}:{season}"


def _unused_movies(since: str, grace_until: str) -> list[dict[str, Any]]:
    """Movies nobody played since `since`, without those added recently (the rule of insights.dead_storage)."""
    rows = db.query_all(
        f"""
        SELECT i.id, i.name, i.type, i.production_year, i.tmdb_id, i.series_id, i.size_bytes, i.date_created,
               (SELECT MAX(p.started_at) FROM playback p
                 WHERE p.item_id = i.id AND p.watched_seconds >= {MIN_PLAY_SECONDS} {stats.watching_only("p.")}) AS last_played
          FROM items i
         WHERE i.type = 'Movie' AND i.is_missing = 0
           AND (i.date_created IS NULL OR substr(i.date_created, 1, 10) < ?)
        """, (grace_until,))
    return [{**r, "key": movie_key(r)} for r in rows if not r["last_played"] or r["last_played"] < since]


def _seasons() -> list[dict[str, Any]]:
    """Every season in the library. Specials and episodes without a season's number are no season to finish."""
    return db.query_all(
        """
        SELECT series_id, parent_index_number AS season, MAX(series_name) AS name, MAX(tmdb_id) AS tmdb_id,
               COUNT(*) AS episode_count, COALESCE(SUM(size_bytes), 0) AS size_bytes, MAX(date_created) AS date_created
          FROM items
         WHERE type = 'Episode' AND is_missing = 0 AND series_id IS NOT NULL AND parent_index_number > 0
         GROUP BY series_id, parent_index_number
        """)


def _watching() -> list[dict[str, Any]]:
    """A row per viewer and season: how many of its present episodes they finished and when they last played one.

    An episode is finished by the furthest position or by the time watched, whichever is more (as in
    insights.never_finished): an import has no position, and a play recorded only in part still ends at the end.
    Episodes that left the library are in too - not as finished ones, but whoever plays them is watching the series.
    """
    seen = dialect.greatest(db.current_dialect(), "COALESCE(MAX(p.position_ticks), 0)", "SUM(p.watched_seconds) * 10000000.0")
    return db.query_all(
        f"""
        SELECT viewer, series_id, season, SUM(finished) AS finished, MAX(last_played) AS last_played
          FROM (SELECT COALESCE(p.user_id, p.user_name, '') AS viewer, i.series_id, i.parent_index_number AS season,
                       CASE WHEN i.is_missing = 0 AND i.runtime_ticks > 0
                             AND {seen} >= i.runtime_ticks * {FINISHED_SHARE} THEN 1 ELSE 0 END AS finished,
                       MAX(p.started_at) AS last_played
                  FROM playback p
                  JOIN items i ON i.id = p.item_id
                 WHERE i.type = 'Episode' AND i.series_id IS NOT NULL AND p.watched_seconds >= {MIN_PLAY_SECONDS}
                   {stats.watching_only("p.")}
                 GROUP BY COALESCE(p.user_id, p.user_name, ''), i.id, i.series_id, i.parent_index_number, i.is_missing,
                          i.runtime_ticks) episodes
         GROUP BY viewer, series_id, season
        """)


def _season_groups(since: str, grace_until: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(finished seasons, unused seasons) - quiet since `since`, with nobody on the way to them.

    Whoever watched the series since then without having finished the season holds it back in both groups: with one
    viewer in the third season, the fourth nobody has opened yet is next, not unused. Whoever paused for longer
    has given the series up and holds nothing. Nor does whoever has finished a later season hold the earlier ones:
    they will hardly return to an episode they skipped, or watched where nobody recorded it.
    """
    by_season: dict[tuple[str, int], list[dict[str, Any]]] = {}
    series_last: dict[tuple[str, str], str] = {}        # (series, viewer): their last play of any of its episodes
    for row in _watching():
        by_season.setdefault((row["series_id"], row["season"]), []).append(row)
        who = row["series_id"], row["viewer"]
        series_last[who] = max(series_last.get(who, ""), row["last_played"])
    current: dict[str, set[str]] = {}
    for (series_id, viewer), last in series_last.items():
        if last >= since:
            current.setdefault(series_id, set()).add(viewer)

    expected = sonarr.open_seasons() if sonarr.is_connected() else set()
    finished, unused = [], []
    seasons = _seasons()
    furthest: dict[tuple[str, str], int] = {}           # (series, viewer): the last season they have finished
    for season in seasons:
        for v in by_season.get((season["series_id"], season["season"]), []):
            if v["finished"] >= season["episode_count"]:
                who = season["series_id"], v["viewer"]
                furthest[who] = max(furthest.get(who, 0), season["season"])
    for season in seasons:
        place = season["series_id"], season["season"]
        viewers = by_season.get(place, [])
        done = {v["viewer"] for v in viewers if v["finished"] >= season["episode_count"]}
        last_played = max((v["last_played"] for v in viewers), default="")
        on_the_way = {viewer for viewer in current.get(season["series_id"], ())
                      if furthest.get((season["series_id"], viewer), 0) < season["season"]}
        if last_played >= since or on_the_way:
            continue
        added = (season["date_created"] or "")[:10]
        row = {**season, "key": season_key(*place), "type": "Episode", "last_played": last_played,
               "finished_by": len(done), "viewers": len(viewers)}
        if done:
            # Everything there is has been watched, but there is more to come: neither finished nor unused.
            if added < since[:10] and place not in expected:
                finished.append(row)
        elif added < grace_until:
            unused.append(row)
    return finished, unused


def _group(rows: list[dict[str, Any]], kept: set[str], show: str) -> dict[str, Any]:
    """One table: the biggest titles first, without the kept ones. Of those nobody has played the longest waiting come
    first: there the time says more than the size. The count and the size are of all of them, not only of the rows shown. Not under the key `items`: a template would get the dictionary's method instead."""
    rows = sorted((r for r in rows if r["key"] not in kept and (show == ALL or bool(r["last_played"]) == (show == PLAYED))),
                  key=lambda r: (-(r["size_bytes"] or 0), r["name"] or "", r["key"]))
    if show == NEVER:
        rows.sort(key=lambda r: r["date_created"] or "9999")        # without a date last; the same day by size
    return {"title_count": len(rows), "size_bytes": sum(r["size_bytes"] or 0 for r in rows),
            "rows": app_links.with_app_links(rows[:INSIGHT_ROWS])}


def overview(days: int = DEFAULT_PERIOD, show: str = ALL) -> dict[str, Any]:
    """The whole page: the three groups, their sum, what is kept and since when the history tells anything."""
    since = _bounds(days)[0]
    grace_until = (datetime.now(UTC) - timedelta(days=NEW_ITEM_GRACE_DAYS)).strftime("%Y-%m-%d")
    keeping = kept()
    keys = {k["title_key"] for k in keeping}
    finished, unused = _season_groups(since, grace_until)
    groups = {"finished_seasons": _group(finished, keys, show), "unused_movies": _group(_unused_movies(since, grace_until), keys, show),
              "unused_seasons": _group(unused, keys, show)}
    recorded = stats.first_record()
    return {**groups, "title_count": sum(g["title_count"] for g in groups.values()),
            "size_bytes": sum(g["size_bytes"] for g in groups.values()), "kept": keeping,
            "history_from": recorded, "history_complete": bool(recorded) and recorded[:10] <= since[:10]}


# ---------------------------------------------------------------------------
# What is kept
# ---------------------------------------------------------------------------

def _title(key: str) -> dict[str, Any] | None:
    """The title of a key as it is in the library now: its name, season and address. None = no such title."""
    kind, _, rest = key.partition(":")
    if kind == SEASON:
        series_id, _, number = rest.rpartition(":")
        if not (number.isascii() and number.isdigit() and len(number) < 6):
            return None
        name = db.query_value("SELECT MAX(series_name) FROM items WHERE type = 'Episode' AND is_missing = 0 AND series_id = ?"
                              " AND parent_index_number = ?", (series_id, int(number)), default=None)
        return {"name": name, "season": int(number), "url": f"/series/{series_id}"} if name else None
    column = {MOVIE: "tmdb_id", ITEM: "id"}.get(kind)
    row = db.query_one(f"SELECT id, name FROM items WHERE type = 'Movie' AND is_missing = 0 AND {column} = ? ORDER BY id LIMIT 1",
                       (rest,)) if column and rest else None
    return {"name": row["name"], "season": None, "url": f"/item/{row['id']}"} if row else None


def keep(key: str) -> bool:
    """Keep a title: it leaves the page until released. False = there is no such title in the library."""
    title = _title(key)
    if title is None:
        return False
    with db.connect() as conn:
        conn.execute("INSERT INTO cleanup_keep (title_key, name, kept_at) VALUES (?, ?, ?) ON CONFLICT (title_key) DO NOTHING",
                     (key, title["name"], db.utcnow()))
    return True


def release(key: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM cleanup_keep WHERE title_key = ?", (key,))


def kept() -> list[dict[str, Any]]:
    """What is kept, the last one first. A title that left the library stays under the name it was kept by, without a link."""
    rows = db.query_all("SELECT title_key, name, kept_at FROM cleanup_keep ORDER BY kept_at DESC, title_key")
    gone = {"season": None, "url": ""}
    return [{**gone, **r, **(_title(r["title_key"]) or {})} for r in rows]

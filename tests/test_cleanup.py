# -*- coding: utf-8 -*-
r"""The clean-up page: what could go, and what is kept.

Watched here, each rule by a case of its own:

* a season is finished when somebody saw every episode - by the furthest position or by the time watched, over
  several plays too; one episode short, a play under two minutes or an unknown length is not enough;
* it waits while anybody watches the series without having finished the season, while an episode is new, and while
  Sonarr expects more; whoever gave the series up does not hold it;
* movies and whole seasons nobody played are unused, not those added recently, and not the next season of a series
  somebody is watching;
* a title is in one group only, and the sums count the titles over the limit of rows too;
* "keep" takes a title off the page, holds when its file is replaced, and can be taken back;
* the page and its buttons are the administrator's, the links only of connected apps.

Run:
    .venv/bin/python tests/test_cleanup.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

_tmp = tempfile.mkdtemp()
os.environ["JELLYFIN_URL"] = "http://127.0.0.1:1"
os.environ["JELLYFIN_API_KEY"] = "test-key"
os.environ["JELLYSCOPE_HOME"] = _tmp
os.environ["DATABASE_PATH"] = str(Path(_tmp) / "cleanup.db")
os.environ["SECRET_KEY"] = "test-key-long-enough-for-signing"
os.environ["JELLYSCOPE_DEMO"] = "0"

from _apps import connect_radarr, connect_sonarr, login, no_network  # noqa: E402

from jellyscope import accounts, cleanup, db  # noqa: E402
from jellyscope.arr import sonarr  # noqa: E402

failures = 0


def check(condition: bool, label: str, detail: object = "") -> None:
    global failures
    print(f"{'OK    ' if condition else 'FAIL  '} {label} {detail if not condition else ''}")
    if not condition:
        failures += 1


db.init_db()
no_network()
accounts.create("admin", "longpassword", is_admin=True)
accounts.create("reader", "longpassword")
HOUR = 3600
GB = 10 ** 9


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime(db.TIME_FORMAT)


def item(item_id: str, kind: str = "Episode", added: float = 900, size: int = GB, runtime: int = HOUR, **more: object) -> None:
    row = {"id": item_id, "name": item_id, "type": kind, "size_bytes": size, "runtime_ticks": runtime * 10_000_000,
           "date_created": ago(added).replace(" ", "T") + "Z", "is_missing": 0, **more}
    with db.connect() as conn:
        conn.execute(f"INSERT INTO items ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def season(series: str, number: int, episodes: int = 2, **more: object) -> None:
    for episode in range(1, episodes + 1):
        item(f"{series}-{number}-{episode}", series_id=series, series_name=series.title(), parent_index_number=number,
             index_number=episode, tmdb_id="77", **more)


_plays = 0


def play(item_id: str, days_ago: float, who: str = "anna", seconds: int = HOUR, position: float = 0) -> None:
    global _plays
    _plays += 1
    with db.connect() as conn:
        conn.execute("INSERT INTO playback (session_key, user_id, user_name, item_id, item_name, item_type, started_at, last_seen_at,"
                     " watched_seconds, position_ticks, is_active) VALUES (?, ?, ?, ?, ?, 'Episode', ?, ?, ?, ?, 0)",
                     (f"s{_plays}", who, who, item_id, item_id, ago(days_ago), ago(days_ago), seconds, int(position * HOUR * 10_000_000)))


def whole(series: str, number: int, days_ago: float, who: str = "anna", episodes: int = 2) -> None:
    for episode in range(1, episodes + 1):
        play(f"{series}-{number}-{episode}", days_ago, who)


def clear() -> None:
    with db.connect() as conn:
        for table in ("playback", "items", "cleanup_keep", "sonarr_title"):
            conn.execute(f"DELETE FROM {table}")


def names(group: str, days: int = 60) -> list[str]:
    return [r["key"].split(":", 1)[1] for r in cleanup.overview(days)[group]["rows"]]


def finished(days: int = 60) -> list[str]:
    return names("finished_seasons", days)


def unused(days: int = 60) -> list[str]:
    return names("unused_seasons", days)


print("--- a finished season ---")
season("whole", 1)
whole("whole", 1, 100)
check(finished() == ["whole:1"] and unused() == [], "every episode watched, quiet since", (finished(), unused()))
row = cleanup.overview(60)["finished_seasons"]["rows"][0]
check((row["episode_count"], row["size_bytes"], row["finished_by"], row["viewers"]) == (2, 2 * GB, 1, 1), "its numbers", row)
season("position", 1, 1)
play("position-1-1", 100, seconds=600, position=0.9)
season("parts", 1, 1)
play("parts-1-1", 102, seconds=1600)
play("parts-1-1", 101, seconds=1600)
season("credits", 1, 1)
play("credits-1-1", 100, seconds=int(HOUR * 0.86))
check({"position:1", "parts:1", "credits:1"} <= set(finished()), "by the position, in several plays, without the credits", finished())
season("short", 1, 1)
play("short-1-1", 100, seconds=int(HOUR * 0.84))
season("gap", 1, 3)
whole("gap", 1, 100)
season("click", 1, 1)
play("click-1-1", 100, seconds=60, position=1)
season("unknown", 1, 1, runtime=0)
play("unknown-1-1", 100)
season("two", 1)
play("two-1-1", 100, "anna")
play("two-1-2", 100, "ben")
check(not {"short:1", "gap:1", "click:1", "unknown:1", "two:1"} & set(finished()),
      "not before the end, with an episode left, by a click, of an unknown length, or by two people together", finished())
season("special", 0, 1)
whole("special", 0, 100, episodes=1)
item("numberless", series_id="numberless", series_name="N", parent_index_number=None)
check(not [n for n in finished() + unused() if n.startswith(("special", "numberless"))], "specials and episodes without a season are not listed")

print("--- what holds a season back ---")
clear()
season("fresh", 1)
whole("fresh", 1, 45)
check(finished() == [] and finished(30) == ["fresh:1"] and unused() == [], "played in the period: not yet, in a shorter one yes", (finished(), finished(30)))
season("way", 1)
season("way", 2)
season("way", 3)
whole("way", 1, 100, "anna")
whole("way", 2, 95, "anna")
play("way-1-1", 100, "ben")
play("way-2-1", 10, "ben")
check(not [n for n in finished() + unused() if n.startswith("way")], "somebody on the way holds all they have not finished, the next season too", (finished(), unused()))
season("ahead", 1)
season("ahead", 2)
whole("ahead", 1, 100)
play("ahead-2-1", 5)
check("ahead:1" in finished() and "ahead:2" not in unused(), "whoever finished it and goes on does not hold it", (finished(), unused()))
season("left", 1)
whole("left", 1, 100, "anna")
play("left-1-1", 90, "ben")
check("left:1" in finished(), "whoever gave the series up does not hold it", finished())
row = next(r for r in cleanup.overview(60)["finished_seasons"]["rows"] if r["series_id"] == "left")
check((row["finished_by"], row["viewers"]) == (1, 2), "and is counted among its viewers", row)
season("skipped", 1, 3)
season("skipped", 2)
season("skipped", 3)
play("skipped-1-3", 100)
whole("skipped", 2, 5)
check("skipped:1" in unused() and "skipped:1" not in finished() and "skipped:3" not in unused(),
      "whoever finished a later season does not hold the earlier one, only the next", (finished(), unused()))
season("middle", 1, 3)
season("middle", 2)
play("middle-1-3", 100)
play("middle-2-1", 5)
check("middle:1" not in unused(), "a later season only begun is not enough", unused())
season("gone", 1)
whole("gone", 1, 100, "anna")
item("gone-2-1", series_id="gone", series_name="Gone", parent_index_number=2, is_missing=1)
play("gone-2-1", 5, "ben")
check("gone:1" not in finished(), "an episode that left the library tells who is watching, too", finished())
season("more", 1, 1)
whole("more", 1, 100, episodes=1)
item("more-1-2", added=30, series_id="more", series_name="More", parent_index_number=1)
with db.connect() as conn:
    conn.execute("UPDATE items SET is_missing = 1 WHERE id = 'more-1-2'")
check("more:1" in finished(), "an episode gone from the library is not waited for", finished())
season("new", 1, 1, added=30)
whole("new", 1, 100, episodes=1)
check("new:1" not in finished() and "new:1" not in unused(), "a new episode: not yet", finished())

print("--- Sonarr expects more ---")
clear()
connect_sonarr()
season("airing", 1)
whole("airing", 1, 100)
season("closed", 1)
whole("closed", 1, 100)


def counts(files: int, total: int, **more: object) -> dict:
    return {"episodeFileCount": files, "totalEpisodeCount": total, **more}


records = [{"id": 1, "title": "Airing", "seasons": [
    {"seasonNumber": 1, "monitored": True, "statistics": counts(2, 8)},
    {"seasonNumber": 2, "monitored": False, "statistics": counts(0, 8)},
    {"seasonNumber": 3, "monitored": False, "statistics": counts(3, 3, nextAiring="2027-02-01T00:00:00Z")},
    {"seasonNumber": 4, "monitored": True, "statistics": counts(8, 8)}, {"seasonNumber": 5}, "nonsense", {"statistics": 3}]},
    {"id": 2, "title": "Closed", "seasons": None}]
rows = sonarr.title_rows(records)
check([r["open_seasons"] for r in rows] == ["1 3", ""], "open: incomplete and watched over by Sonarr, or with an episode to air", rows)
now = db.utcnow()
with db.connect() as conn:
    conn.executemany("INSERT INTO sonarr_title (title_id, name, jellyfin_id, slug, open_seasons, synced_at) VALUES (?, ?, ?, ?, ?, ?)",
                     [(1, "Airing", "airing", "airing", rows[0]["open_seasons"], now), (2, "Closed", "closed", "closed", "", now),
                      (3, "Old", "closed", "old", "1", "2020-01-01 00:00:00")])
check(finished() == ["closed:1"] and unused() == [], "a season with episodes to come is neither finished nor unused", (finished(), unused()))
check([link["name"] for link in cleanup.overview(60)["finished_seasons"]["rows"][0]["app_links"]] == ["Sonarr"], "a season links to Sonarr")
db.set_setting("arr_sonarr_enabled", "0")
db.forget_settings()
check(set(finished()) == {"airing:1", "closed:1"} and not any(r["app_links"] for r in cleanup.overview(60)["finished_seasons"]["rows"]),
      "without Sonarr its word does not count and there are no links", finished())

print("--- unused ---")
clear()
season("dust", 1, 3)
season("touched", 1)
play("touched-1-1", 20)
season("old", 1)
play("old-1-1", 100)
season("late", 1, added=40)
for film, added in (("never", 900), ("long", 900), ("lately", 900), ("arrived", 40)):
    item(film, "Movie", added, tmdb_id=film)
play("long", 100)
play("lately", 20)
play("never", 5, seconds=60)
check(set(unused()) == {"dust:1", "old:1"}, "seasons without a play in the period, not the recently added", unused())
check(set(names("unused_movies")) == {"never", "long"}, "movies the same; a click is no play", names("unused_movies"))
whole("dust", 1, 100, episodes=3)
page = cleanup.overview(60)
check("dust:1" in finished() and "dust:1" not in unused(), "a finished season is not unused as well")
check(page["size_bytes"] == sum(r["size_bytes"] for g in ("finished_seasons", "unused_movies", "unused_seasons") for r in page[g]["rows"]) == 7 * GB
      and page["title_count"] == 4, "the sum counts every title once", (page["size_bytes"], page["title_count"]))
for number in range(150):
    item(f"many{number}", "Movie", size=number + 1, tmdb_id=f"m{number}")
page = cleanup.overview(60)["unused_movies"]
check(len(page["rows"]) == 100 and page["title_count"] == 152 and page["size_bytes"] == 2 * GB + 150 * 151 // 2
      and page["rows"][0]["size_bytes"] == GB, "the biggest hundred are shown, all are counted", (len(page["rows"]), page["title_count"]))

print("--- played before, never played, both ---")
clear()
for film, added, size in (("seen", 900, 1), ("seen-big", 800, 5), ("waiting", 900, 2), ("waiting-longer", 1200, 1), ("undated", 1, 9)):
    item(film, "Movie", added, size=size, tmdb_id=film)
with db.connect() as conn:
    conn.execute("UPDATE items SET date_created = NULL WHERE id = 'undated'")
play("seen", 100)
play("seen-big", 100)
play("waiting", 100, seconds=60)
season("begun", 1, 3)
play("begun-1-1", 100)
season("unopened", 1)
season("done", 1)
whole("done", 1, 100)


def shown(show: str) -> list[list[str]]:
    page = cleanup.overview(60, show)
    return [[r["key"].split(":", 1)[1] for r in page[g]["rows"]] for g in ("finished_seasons", "unused_movies", "unused_seasons")]


check(shown("played") == [["done:1"], ["seen-big", "seen"], ["begun:1"]], "played before, the biggest first", shown("played"))
check(shown("never") == [[], ["waiting-longer", "waiting", "undated"], ["unopened:1"]],
      "never played (a click is no play), the longest waiting first, without a date last", shown("never"))
check([sorted(a + b) for a, b in zip(shown("played"), shown("never"))] == [sorted(g) for g in shown("all")], "together they are all", shown("all"))
check(cleanup.overview(60, "never")["title_count"] == 4 and cleanup.overview(60, "never")["size_bytes"] == 12 + 2 * GB, "the sums follow the choice")

print("--- keep ---")
clear()
item("film", "Movie", tmdb_id="603")
item("bare", "Movie", tmdb_id=None)
season("dust", 2)
check(all(cleanup.keep(key) for key in ("movie:603", "item:bare", "season:dust:2")), "a movie, one without a TMDB id and a season are kept")
check(cleanup.overview(60)["title_count"] == 0 and len(cleanup.kept()) == 3, "and are off the page", cleanup.overview(60)["title_count"])
with db.connect() as conn:
    conn.execute("DELETE FROM items WHERE id = 'film'")
check(next(k for k in cleanup.kept() if k["title_key"] == "movie:603")["url"] == "", "a title gone from the library stays by its name, without a link")
item("better-file", "Movie", tmdb_id="603")
check(names("unused_movies") == [] and next(k for k in cleanup.kept() if k["title_key"] == "movie:603")["url"] == "/item/better-file",
      "a replaced file is the same title", names("unused_movies"))
cleanup.release("movie:603")
check(names("unused_movies") == ["603"], "released, it is back")
for nonsense in ("", "movie:", "movie:1", "season:dust:x", "season:dust:9", "season:dust", "user:1", "item:dust-2-1", "season:dust:" + "9" * 40):
    check(not cleanup.keep(nonsense), f"no such title: {nonsense[:30]!r}")
check("cleanup_keep" in db.TABLES, "the backup and the change of the database carry it")

print("--- the page ---")
connect_radarr()
with db.connect() as conn:
    conn.execute("INSERT INTO radarr_title (title_id, name, tmdb_id, synced_at) VALUES (1, 'F', '603', ?)", (db.utcnow(),))
admin, reader = login("admin"), login("reader")
check("Nothing here" in admin.get("/video/cleanup").text and 'value="movie:603"' not in admin.get("/video/cleanup").text,
      "the page starts with what has been played before")
text = admin.get("/video/cleanup?show=never").text
check('value="movie:603"' in text and "Finished seasons" not in text, "a click shows what nobody has played, without the finished seasons")
check('value="movie:603"' in admin.get("/video/cleanup?show=nonsense").text, "the choice is remembered, a nonsense one is not taken")
admin.get("/video/cleanup?show=played")
play("better-file", 400)
text = admin.get("/video/cleanup").text
check('name="title_key" value="movie:603"' in text and "/movie/603" in text and 'value="season:dust:2"' in text, "the movie with its button and link, the kept season")
check(re.search(r'aria-current="[^"]*"[^>]*href="/video/cleanup\?days=60"|href="/video/cleanup\?days=60"[^>]*aria-current', text) is not None, "60 days by default")
check('href="/video/cleanup"' in text and 'href="/video/cleanup"' in admin.get("/video/insights?days=365").text, "in the menu, and linked from Insights")
admin.get("/video/cleanup?days=365")
text = admin.get("/video/cleanup?days=5").text
check(re.search(r'class="chip active"[^>]*days=365', text) is not None, "the chosen time is remembered, a nonsense one is not taken")
admin.post("/video/cleanup/keep", data={"title_key": "movie:603"})
check(names("unused_movies") == [], "the button keeps")
admin.post("/video/cleanup/release", data={"title_key": "movie:603"})
check(names("unused_movies") == ["603"], "and the other one releases")
check("no longer in the library" in admin.post("/video/cleanup/keep", data={"title_key": "movie:1"}).text, "an unknown title is refused with a message")
check(reader.get("/video/cleanup").status_code == 403 and 'href="/video/cleanup"' not in reader.get("/video/insights").text,
      "a reader has no such page, no menu and no link")
check([reader.post(f"/video/cleanup/{action}", data={"title_key": "movie:603"}).status_code for action in ("keep", "release")] == [403, 403]
      and names("unused_movies") == ["603"], "nor its buttons")

print(f"DONE - failures: {failures}")
sys.exit(1 if failures else 0)

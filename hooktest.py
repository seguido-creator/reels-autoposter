"""Hook testing: the same Reel with 3 different openings, posted at least 24 hours apart on the same Page.

Only the opening changes (on-screen hook text + first spoken line). Scenes 2..n, the footage, the voice and
the caption stay the same. Per page, switched on with config image.hook_test.enabled = true (owner approval).

Flow
1. explainer.make() writes the script with 3 hooks in fixed styles (question, shocking_fact, nobody_tells_you),
   renders variant 1 as usual and the other two from the same script and clips (render_variants below).
2. images.py posts variant 1 in its slot and calls queue(): the other two go to the Drive folder
   "Reels Autoposter - Hook tests" and to the HookTests tab as "queued".
3. At a later slot of the same Page, with the same local time, at least gap_hours (24) after the previous variant,
   images.py calls next_due() and posts the queued variant instead of making a new Reel (no extra Gemini cost).
4. measure() (called from analytics.py every runner loop) reads each variant's numbers once it is 24 hours old:
   views (plays) and 3-second retention from Facebook's Reels insights. When every variant of a test is measured,
   the winner (most people still watching at 3 seconds = views x 3s retention) is marked.
5. shorts-crossposter sends only the winner to YouTube Shorts, Instagram (Trial Reel) and TikTok; it reads the
   HookTests tab and each sidecar's hook_test_id / hook_variant.
"""
import datetime as dt
import json
import os
import re
from pathlib import Path

from common import log, utcnow

TAB = "HookTests"
HEADER = ["test_id", "page", "topic", "variant", "style", "hook", "intro_vo", "status", "slot_time",
          "due_after_utc", "posted_at_utc", "fb_post_id", "drive_mp4_id", "secs", "views_24h", "ret_3s",
          "hold_3s", "checked_at_utc", "winner", "note", "caption", "ret_5s", "fb_secs"]
FOLDER = "Reels Autoposter - Hook tests"

# The three styles the owner asked for (Dec 2026). Order of posting rotates from test to test so no style
# always gets the first (or last) slot.
STYLES = [
    ("question", "a direct question the viewer instantly wants answered (\"Why does X...?\", \"Did you know...?\")"),
    ("shocking_fact", "one verified, genuinely surprising fact or number up front (true and checkable, never "
                      "exaggerated, no \"first ever\" claims unless certain; use only facts that are in this Reel)"),
    ("nobody_tells_you", "a \"what nobody tells you about X\" style opening that promises a little-known point the "
                         "video really delivers; word it honestly (e.g. \"Most people never learn this about X\", "
                         "\"Your history class skipped this about X\"), never claim that literally no one knows it"),
]
STYLE_NAMES = [s for s, _ in STYLES]


def settings(page):
    hs = (page.get("image") or {}).get("hook_test") or {}
    return {"enabled": bool(hs.get("enabled")) and not page.get("youtube_only"),
            "gap_hours": float(hs.get("gap_hours") or 24),
            "max_wait_hours": float(hs.get("max_wait_hours") or 120),
            "slots": [str(x) for x in hs.get("slots") or []]}


def starts_test(page, label):
    """A new Reel in this slot gets a hook test: page switched on, and the slot is one of hook_test.slots
    (empty = every slot). Other slots keep making fresh Reels."""
    st = settings(page)
    return st["enabled"] and (not st["slots"] or slot_time(label) in st["slots"])


def has_queued(sheet, page):
    """True while a test on this page still has versions waiting: no new test starts until it finishes."""
    try:
        return any(r["page"] == page["key"] and r["status"] in ("queued", "posting") for r in _rows(tab(sheet)))
    except Exception:
        return True  # unsure: make a fresh Reel without a test rather than overlap tests


def enabled(page):
    return settings(page)["enabled"]


def prompt_rules():
    """Replaces the 'hooks' instruction in the explainer prompt when a page runs hook tests."""
    lines = "\n".join(f"  {i + 1}. style \"{s}\": {d}" for i, (s, d) in enumerate(STYLES))
    return ("\nHOOK TEST: this Reel is posted three times with different openings, so the 3 hooks MUST use exactly "
            "these styles, in this order:\n" + lines + "\nEach intro_vo must flow into scene 2 exactly the same way "
            "(scene 2 onwards is shared by all three versions), so do not refer back to the opening later in the "
            "script. Keep all three equally honest and equally strong.\n")


def variants_from(data):
    """[{style, hook, intro_vo}] in STYLES order from the script's 3 hook options (missing styles dropped)."""
    out = {}
    for h in data.get("hooks") or []:
        if not isinstance(h, dict) or not str(h.get("hook", "")).strip() or not str(h.get("intro_vo", "")).strip():
            continue
        st = re.sub(r"[^a-z_]", "", str(h.get("style", "")).lower().replace(" ", "_").replace("-", "_"))
        if st not in STYLE_NAMES:
            st = next((s for s in STYLE_NAMES if s not in out), "")
        if st and st not in out:
            out[st] = {"style": st, "hook": str(h["hook"]).strip(), "intro_vo": str(h["intro_vo"]).strip()}
    return [out[s] for s in STYLE_NAMES if s in out]


# ---------------------------------------------------------------- sheet helpers
def tab(sheet):
    try:
        ws = sheet.worksheet(TAB)
    except Exception:
        ws = sheet.add_worksheet(title=TAB, rows=2, cols=len(HEADER))
        ws.update(values=[HEADER], range_name="A1")
        ws.freeze(rows=1)
        return ws
    first = ws.row_values(1)
    if first != HEADER and first == HEADER[:len(first)]:
        if ws.col_count < len(HEADER):
            ws.add_cols(len(HEADER) - ws.col_count)
        ws.update(values=[HEADER], range_name="A1")
    return ws


def _rows(ws):
    vals = ws.get_all_values()
    out = []
    for i, r in enumerate(vals[1:], start=2):
        d = {c: (r[j] if j < len(r) else "") for j, c in enumerate(HEADER)}
        d["_row"] = i
        out.append(d)
    return out


def _set(ws, row, changes):
    data = []
    for k, v in changes.items():
        col = HEADER.index(k) + 1
        a1 = ""
        n = col
        while n:
            n, rem = divmod(n - 1, 26)
            a1 = chr(65 + rem) + a1
        data.append({"range": f"{a1}{row['_row']}", "values": [[v]]})
    if data:
        ws.batch_update(data, value_input_option="RAW")
    row.update(changes)


def _when(x):
    try:
        t = dt.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def order_for(n_tests):
    """Rotates which style is posted first: test 0 -> q,s,n; test 1 -> s,n,q; test 2 -> n,q,s ..."""
    k = n_tests % len(STYLE_NAMES)
    return STYLE_NAMES[k:] + STYLE_NAMES[:k]


def first_style(sheet, page):
    """The style to post first for this page's next test."""
    try:
        n = len({r["test_id"] for r in _rows(tab(sheet)) if r["page"] == page["key"]})
    except Exception:
        n = 0
    return order_for(n)[0]


# ---------------------------------------------------------------- queue + post
def _folder(drive):
    q = (f"name='{FOLDER}' and mimeType='application/vnd.google-apps.folder' and trashed=false and 'me' in owners")
    found = drive.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    return found[0]["id"] if found else drive.files().create(
        body={"name": FOLDER, "mimeType": "application/vnd.google-apps.folder"}, fields="id").execute()["id"]


def slot_time(label):
    m = re.search(r"(\d{2}:\d{2})\s*$", str(label).replace(" (failed)", ""))
    return m.group(1) if m else ""


def queue(sheet, page, card, variants, first, fb_post_id, label, caption, secs):
    """Logs the posted first variant and queues the others (their mp4 files go to Drive)."""
    from common import drive_service, google_creds, upload_render
    ws = tab(sheet)
    n_tests = len({r["test_id"] for r in _rows(ws) if r["page"] == page["key"]})
    test_id = f"{page['key']}-{utcnow():%Y%m%d%H%M}"
    order = [s for s in order_for(n_tests) if any(v["style"] == s for v in variants)]
    drive = drive_service(google_creds())
    folder = _folder(drive)
    now = utcnow().isoformat(timespec="seconds")
    rows = []
    for v in sorted(variants, key=lambda v: (v["style"] != first,
                                             order.index(v["style"]) if v["style"] in order else 9)):
        letter = "ABC"[len(rows)]
        if v["style"] == first:
            rows.append([test_id, page["key"], card.get("topic", "")[:80], letter, v["style"], v["hook"],
                         v["intro_vo"], "posted", slot_time(label), "", now, fb_post_id, "", f"{secs:.1f}",
                         "", "", "", "", "", "", caption[:1500]])
            v["letter"] = letter
            continue
        mp4 = Path(v["mp4"])
        if not mp4.is_file():
            continue
        fid, _ = upload_render(drive, mp4, f"{test_id}_{letter}_{v['style']}.mp4", folder)
        rows.append([test_id, page["key"], card.get("topic", "")[:80], letter, v["style"], v["hook"],
                     v["intro_vo"], "queued", slot_time(label), "", "", "", fid, f"{v.get('secs', secs):.1f}",
                     "", "", "", "", "", "", caption[:1500]])
        v["letter"] = letter
    ws.append_rows(rows, value_input_option="RAW")
    log(f"[{page['key']}] hook test {test_id}: posted {first}, queued "
        + ", ".join(r[4] for r in rows if r[7] == "queued"))
    return test_id, next((r[3] for r in rows if r[4] == first), "A")


def next_due(sheet, page, label, now):
    """The queued variant this slot should post instead of a new Reel, or None.
    Due when: the test's previous variant was posted at least gap_hours ago and this slot has the same local
    time as the test's first slot (fair comparison: same hour of day). A variant waiting longer than
    max_wait_hours is posted at any slot so a test always finishes."""
    st = settings(page)
    if not st["enabled"]:
        return None
    ws = tab(sheet)
    rows = [r for r in _rows(ws) if r["page"] == page["key"]]
    tests = {}
    for r in rows:
        tests.setdefault(r["test_id"], []).append(r)
    here = slot_time(label)
    for tid in sorted(tests):
        vs = sorted(tests[tid], key=lambda r: r["variant"])
        queued = [r for r in vs if r["status"] == "queued"]
        if not queued:
            continue
        posted = [(_when(r["posted_at_utc"]), r) for r in vs if r["posted_at_utc"]]
        last = max((t for t, _ in posted if t), default=None)
        if last is None:
            continue
        waited = (now - last).total_seconds() / 3600
        if waited < st["gap_hours"] - 1.0:  # the slot is checked up to ~30 min before its Reel goes out
            continue
        if here and queued[0]["slot_time"] and here != queued[0]["slot_time"] and waited < st["max_wait_hours"]:
            continue
        return ws, queued[0]
    return None


def post_queued(sheet, page, cfg, ws, row, label, page_id, token):
    """Posts one queued variant. Returns (fb_video_id, note) or raises."""
    from autopost import publish_reel
    from common import download, drive_service, google_creds
    drive = drive_service(google_creds())
    mp4 = Path(f"/tmp/hooktest_{row['test_id']}_{row['variant']}.mp4")
    download(drive, row["drive_mp4_id"], mp4)
    _set(ws, row, {"status": "posting"})
    try:
        vid, state = publish_reel(page_id, token, mp4, row["caption"], cfg["graph_api_version"])
    except Exception as exc:
        fails = 1 + len(re.findall(r"post failed", row.get("note", "")))
        _set(ws, row, {"status": "failed" if fails >= 3 else "queued",
                       "note": (("post failed; " * (fails - 1)) + f"post failed {str(exc)[:120]}")[:300]})
        raise
    _set(ws, row, {"status": "posted", "posted_at_utc": utcnow().isoformat(timespec="seconds"),
                   "fb_post_id": vid})
    return vid, state, mp4


def copy_sidecar(first_fb_id, mp4, new_vid, extra):
    """Saves a posted variant to "Reels Autoposter - Published": same sidecar as the first variant (title,
    sources, caption...), with this variant's Facebook id and hook fields, so the crossposter can pick the winner."""
    from common import drive_service, google_creds, upload_render
    from images import PUBLISHED_FOLDER
    drive = drive_service(google_creds())
    q = (f"name='{PUBLISHED_FOLDER}' and mimeType='application/vnd.google-apps.folder' and trashed=false "
         "and 'me' in owners")
    found = drive.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    if not found:
        raise RuntimeError("Published folder not found")
    folder = found[0]["id"]
    side = drive.files().list(q=f"'{folder}' in parents and name contains '{first_fb_id}' and name contains '.json' "
                                "and trashed=false", fields="files(id,name)", pageSize=5).execute().get("files", [])
    if not side:
        raise RuntimeError(f"sidecar of {first_fb_id} not found")
    meta = json.loads(drive.files().get_media(fileId=side[0]["id"]).execute().decode("utf-8"))
    meta.update(extra, fb_video_id=new_vid, posted_at_utc=utcnow().isoformat(timespec="seconds"))
    stem = f"{meta.get('page', 'X')}_{utcnow():%Y%m%d_%H%M}_{new_vid}"
    tmp = Path(f"/tmp/{stem}.json")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    upload_render(drive, mp4, stem + ".mp4", folder)
    upload_render(drive, tmp, stem + ".json", folder, mime="application/json")
    log(f"saved published copy {stem} (hook variant {extra.get('hook_variant')})")


# ---------------------------------------------------------------- measuring
def retention_at(graph, seconds, duration):
    """Share of plays still watching at `seconds` from Facebook's post_video_retention_graph.
    The graph is a dict of point -> share (0..1, or 0..100). Points are taken as seconds when there are about
    as many as the Reel is long, otherwise as equal steps over the whole length (Facebook uses ~40 steps)."""
    try:
        pts = sorted((float(k), float(v)) for k, v in dict(graph).items())
    except Exception:
        return None
    if len(pts) < 2:
        return None
    if max(v for _, v in pts) > 1.5:
        pts = [(k, v / 100) for k, v in pts]
    last = pts[-1][0]
    if duration and abs(last - duration) <= 2:  # one point per second (Facebook Reels, Dec 2026)
        at = seconds
    else:
        at = seconds / max(duration or 30, 0.1) * last
    for (k0, v0), (k1, v1) in zip(pts, pts[1:]):
        if k0 <= at <= k1:
            return round(v0 + (v1 - v0) * ((at - k0) / (k1 - k0) if k1 > k0 else 0), 3)
    return round(pts[-1][1], 3)


def reel_numbers(api, video_id, token):
    """(views, retention graph dict or None, raw note, Facebook's video length in s). Views = blue_reels_play_count."""
    import requests
    base = f"https://graph.facebook.com/{api}/{video_id}/video_insights"
    views, graph, notes = 0, None, []
    for metric in ("blue_reels_play_count", "fb_reels_total_plays"):
        r = requests.get(base, params={"access_token": token, "metric": metric}, timeout=30)
        data = (r.json().get("data") if r.ok else None) or []
        if data:
            try:
                views = int(((data[0].get("values") or [{}])[0]).get("value") or 0)
                break
            except (TypeError, ValueError):
                pass
        else:
            notes.append(f"{metric}: {r.status_code} {r.text[:80]}")
    try:  # the length Facebook has for the file (our renders end with a short loop tail)
        lr = requests.get(f"https://graph.facebook.com/{api}/{video_id}", timeout=30,
                          params={"access_token": token, "fields": "length"})
        length = float(lr.json().get("length") or 0) if lr.ok else 0.0
    except Exception:
        length = 0.0
    r = requests.get(base, params={"access_token": token, "metric": "post_video_retention_graph"}, timeout=30)
    data = (r.json().get("data") if r.ok else None) or []
    if data:
        val = ((data[0].get("values") or [{}])[0]).get("value")
        if isinstance(val, dict) and val:
            graph = val
    else:
        notes.append(f"retention: {r.status_code} {r.text[:80]}")
    return views, graph, "; ".join(notes), length


def pick_winner(rows):
    """rows: measured variants of one test. Winner = most people still there at 3 s (views x 3s retention);
    by views when retention is missing for any variant. Returns (winning row, close: bool)."""
    if not rows:
        return None, False
    num = lambda v: float(v) if str(v).replace(".", "", 1).isdigit() else None
    use_hold = all(num(r["ret_3s"]) is not None for r in rows)
    # Facebook's Reels graph reads 100% for the first ~3 s (seen Dec 2026), so when every version keeps 99%+ at
    # 3 s the 5 s retention breaks the tie
    use5 = use_hold and all((num(r["ret_3s"]) or 0) >= 0.99 for r in rows) and \
        all(num(r.get("ret_5s", "")) is not None for r in rows)
    if use5:
        key = lambda r: (num(r["views_24h"]) or 0) * (num(r["ret_5s"]) or 0)
    elif use_hold:
        key = lambda r: num(r["hold_3s"]) or 0
    else:
        key = lambda r: num(r["views_24h"]) or 0
    ranked = sorted(rows, key=key, reverse=True)
    top, second = key(ranked[0]), (key(ranked[1]) if len(ranked) > 1 else 0)
    close = bool(second) and (top - second) / max(top, 1) < 0.10
    return ranked[0], close


def measure(cfg, sheet):
    """Records views + 3 s retention for variants that are 24 h old, then marks winners. Cheap: a few API reads."""
    try:
        ws = tab(sheet)
        rows = _rows(ws)
    except Exception as exc:
        log(f"hook tests: sheet not readable ({str(exc)[:100]})")
        return
    if not rows:
        return
    pages = {p["key"]: p for p in cfg.get("pages", []) + cfg.get("image_pages", [])}
    now = utcnow()
    for r in rows:
        if r["status"] != "posted" or r["views_24h"] or not r["fb_post_id"]:
            continue
        t = _when(r["posted_at_utc"])
        page = pages.get(r["page"])
        token = os.environ.get(page["token_env"], "").strip() if page else ""
        if not t or not token or (now - t).total_seconds() < 24 * 3600:
            continue
        views, graph, note, length = reel_numbers(cfg["graph_api_version"], r["fb_post_id"], token)
        secs = length or float(r["secs"] or 0) or 30
        ret = retention_at(graph, 3, secs) if graph else None
        ret5 = retention_at(graph, 5, secs) if graph else None
        changes = {"views_24h": views, "ret_3s": "" if ret is None else ret,
                   "hold_3s": "" if ret is None else round(views * ret, 1),
                   "ret_5s": "" if ret5 is None else ret5, "fb_secs": length or "",
                   "checked_at_utc": now.isoformat(timespec="seconds"), "status": "measured",
                   "note": (note or ("graph " + json.dumps(graph)[:160] if graph else ""))[:300]}
        _set(ws, r, changes)
        log(f"hook test {r['test_id']} {r['variant']} ({r['style']}): {views} views at 24h, 3s retention "
            f"{'n/a' if ret is None else f'{ret:.0%}'}")
    tests = {}
    for r in rows:
        tests.setdefault(r["test_id"], []).append(r)
    for tid, vs in tests.items():
        if any(r["winner"] for r in vs) or any(r["status"] in ("queued", "posting", "posted") for r in vs):
            continue
        measured = [r for r in vs if r["status"] == "measured"]
        if len(measured) < 2:  # nothing to compare (others failed): the lone version wins by default
            if measured:
                _set(ws, measured[0], {"winner": "yes", "note": (measured[0]["note"] + "; only version").strip("; ")})
            continue
        best, close = pick_winner(measured)
        for r in measured:
            _set(ws, r, {"winner": "yes" if r is best else "no"})
        if close:
            _set(ws, best, {"note": (best["note"] + "; close result (<10% ahead)").strip("; ")})
        log(f"hook test {tid}: winner {best['variant']} ({best['style']}: {best['hook']})"
            + (" - close result" if close else ""))

"""Community posts: one short, personal post a day per Page that invites real comments
(the creator style that grows big Pages: plain words, a question people want to answer).

Kinds (rotated by day):
  guess    - a real stock photo + "What is this / what's happening here? Guesses?"; answer revealed later
  teaser   - "This surprises almost everyone... any guesses?"; answer revealed later
  opinion  - a light "this or that" / "keep or skip" debate inside the niche
  story    - a short first-person, relatable moment from the niche + a question
  trust    - (pages listed in community.trust_pages, on trust_days of the month) a scam warning:
             "we will never DM you asking for money"
Reveal: reveal_hours after a guess/teaser post, the Page answers in the comments.

  python community.py              # post whatever is due now (runner calls this every 20 min)
  python community.py --preview FIN [--kind teaser]   # print a post, publish nothing
Switch off with "community": {"enabled": false} in config.json.

Text + photo test ("community": {"test": {...}}): on the listed pages, between start and end (page's local
dates), the daily text post is fact-checked and never a guess photo (kind logged "test-text:<kind>"), and a
second daily post at photo_slots[page] is a real photo (Wikimedia Commons public domain on pages with
image.commons, else Pexels/Pixabay, subject confirmed by Gemini) with a short true story or fact and one open
question (kind "test-photo"), also fact-checked. No video, no Gemini video cost. analytics.py compares them
with the same pages' Reels in the "TextPhotoTest" tab.
"""
import argparse
import datetime as dt
import io
import json
import os
from zoneinfo import ZoneInfo

from common import load_config, log, utcnow

LOG_TAB = "Community"
LOG_HEADER = ["page", "slot", "posted_at_utc", "kind", "topic", "text", "fb_post_id", "answer", "note"]
ROTATION = ["teaser", "opinion", "guess", "story", "teaser", "guess", "opinion"]
TEST_TEXT_KINDS = ["fact", "teaser", "opinion"]

PROMPT = """You are the admin of the Facebook Page "{brand}" and you write its daily COMMUNITY post:
a short, personal, plain-text post like a friendly creator talking to followers, not an ad.
Niche: {angle}
Audience: {audience}
Language and tone: {language}
Write in the first person ("I", "we") as the Page admin. Faceless: never claim a name, age,
family, job, location or experience you can't back up; small everyday observations are fine.
Recent topics (do NOT repeat): {recent}

Kind of post: {kind}
{kind_rules}

Rules for every post:
- 1-3 short lines, max 45 words, max 2 emojis, no hashtags, no links.
- Only true, well-established facts. Never invent statistics, studies, names, prices, laws or dates.
- No engagement bait: never "like if", "share if", "tag someone", "comment YES", "type AMEN",
  "follow us", "wrong answers only", and never ask people to react with an emoji to vote.
- Nothing political, religious, sexual, shocking, or about real people. No individual
  medical, legal or financial advice.

Return JSON with keys:
"topic": 3-6 word label,
"text": the post text,
"answer": the answer the Page will reply with later (1-2 sentences, true, adds a little extra value;
    "" for opinion/story/trust),
"photo_search": 2-4 simple English words for a stock photo that clearly shows the thing ("" unless kind is guess),
"photo_subject": 1-2 words naming the main thing that must be visible in the photo ("" unless guess or photo),
"commons": {commons_hint}"""

KIND_RULES = {
    "guess": ("A photo will show ONE everyday object, tool, part, animal behaviour or situation from the niche "
              "that many people can't name or explain. Ask followers to guess what it is or why it happens. "
              "Do not give the answer. Pick something a stock photo can show clearly."),
    "teaser": ("Tease ONE surprising, true fact from the niche without revealing it, e.g. 'Most people get this "
               "wrong about ... Any guesses?'. Make the question specific enough to answer. Do not give the answer."),
    "opinion": ("A light, harmless debate inside the niche: 'this or that', 'keep or skip', 'worth it or not'. "
                "Share your own short take in one line, then ask theirs. Never about specific brands' quality, "
                "health decisions, money products or people."),
    "story": ("A short, relatable everyday moment from the niche told in first person (a small funny or "
              "familiar situation most of the audience has lived), then ask if it happens to them too. "
              "No invented dramatic events, no claims of expertise or credentials."),
    "photo": ("A real photo will show ONE specific, real thing from the niche (a place, object, tool, everyday "
              "scene, or for history a real historic place, artifact, painting or old photograph). Write 2-3 short "
              "lines: one true, specific story or surprising fact about what the photo shows, then ONE genuine open "
              "question people can answer from their own experience or opinion (not a quiz with one right answer, "
              "not yes/no). Max 55 words. Pick something a photo can clearly show. Do NOT invent personal anecdotes "
              "or things 'I' or 'we' did; state the fact plainly, then ask."),
    "fact": ("ONE true, specific, useful or surprising fact from the niche, said plainly in 1-2 short lines, then ONE "
             "genuine open question people can answer from their own experience or opinion (not a quiz, not yes/no). "
             "Do NOT invent personal anecdotes or things 'I' or 'we' did."),
    "trust": ("A short, warm scam-safety reminder: this Page will NEVER message anyone asking for money, "
              "investments, 'fees', passwords or OTP codes, and never sells courses in DMs. Tell followers "
              "to report and block anyone pretending to be the Page. End with one helpful line."),
}


def all_pages(cfg):
    return [p for p in cfg["pages"] if p.get("image")] + cfg.get("image_pages", [])


def due_slot(page, ccfg, now_utc):
    t = (ccfg.get("slots") or {}).get(page["key"])
    if not t:
        return None
    tz = ZoneInfo(page["timezone"])
    now = now_utc.astimezone(tz)
    hh, mm = (int(x) for x in t.split(":"))
    for off in (0, -1):
        day = (now + dt.timedelta(days=off)).date()
        start = dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
        if start <= now < start + dt.timedelta(hours=ccfg.get("window_hours", 4)):
            return "com " + start.strftime("%Y-%m-%d %H:%M"), start
    return None


def pick_kind(page, ccfg, day):
    if page["key"] in (ccfg.get("trust_pages") or []) and day.day in (ccfg.get("trust_days") or [1, 15]):
        return "trust"
    kinds = ccfg.get("kinds") or ROTATION
    return kinds[day.toordinal() % len(kinds)]


def write_post(page, kind, recent):
    import transform
    from google.genai import types
    style = page.get("image") or {}
    commons_hint = ('for kind photo only: the exact Wikimedia Commons name of a public-domain painting, engraving, '
                    'historic photograph or map of the exact thing (e.g. "Lighthouse of Alexandria engraving"), '
                    'else ""') if (kind == "photo" and style.get("commons")) else '""'
    prompt = PROMPT.replace("{commons_hint}", commons_hint).format(
        brand=page["brand"], angle=style.get("angle") or page.get("content_angle", ""),
        audience=page.get("audience", ""), language=style.get("language") or page.get("language", ""),
        recent="; ".join(recent[-30:]) or "(none yet)", kind=kind, kind_rules=KIND_RULES[kind])
    for _ in range(3):
        resp, _used = transform.generate(transform._gemini_client(), prompt, types.GenerateContentConfig(
            response_mime_type="application/json", temperature=0.95))
        try:
            data = json.loads(resp.text or "{}")
        except Exception:
            data = {}
        if isinstance(data, list):
            data = data[0] if data and isinstance(data[0], dict) else {}
        if str(data.get("text", "")).strip():
            return {k: str(data.get(k) or "").strip() for k in
                    ("topic", "text", "answer", "photo_search", "photo_subject", "commons")}
    raise RuntimeError("AI community post came back empty")


def test_on(ccfg, page_key, day):
    """The text+photo test block when it runs on this page on this local date, else None."""
    t = ccfg.get("test") or {}
    if page_key not in (t.get("pages") or []):
        return None
    try:
        start, end = dt.date.fromisoformat(t["start"]), dt.date.fromisoformat(t["end"])
    except Exception:
        return None
    return t if start <= day <= end else None


def fact_check(page, post):
    """Fact-checks a post in place (fix -> corrected text). Raises if it fails or no check was possible."""
    import factcheck
    res = factcheck.check(page, post["text"] + ("\nLater answer: " + post["answer"] if post.get("answer") else ""),
                          [post.get("topic", ""), post.get("photo_subject", "")],
                          '{"text": "...", "answer": "..."}')
    if res["verdict"] == "fail":
        raise RuntimeError("fact-check FAILED: " + "; ".join(map(str, res.get("issues") or []))[:250])
    if res["verdict"] == "fix":
        fix = res.get("corrected") or {}
        if str(fix.get("text") or "").strip():
            post["text"] = str(fix["text"]).strip()
        if post.get("answer") and str(fix.get("answer") or "").strip():
            post["answer"] = str(fix["answer"]).strip()
    return f"factcheck {res['verdict']} " + " ".join(res.get("sources", [])[:2])


def real_photo(page, post, used):
    """(jpeg bytes, photo id, credit) for a photo post: Wikimedia Commons public domain first on pages with
    image.commons, else Pexels/Pixabay with the subject confirmed by Gemini. (None, None, None) if nothing fits."""
    from pathlib import Path
    if (page.get("image") or {}).get("commons") and post.get("commons"):
        import explainer
        hit = explainer.commons_image(post["commons"], taken=used)
        if hit and hit.get("image_path"):
            from PIL import Image
            img = Image.open(hit["image_path"]).convert("RGB")
            img.thumbnail((1350, 1350))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=90)
            who = f" ({hit['credit']})" if hit.get("credit") else ""
            return buf.getvalue(), hit["id"], f"Image: Wikimedia Commons, public domain{who}"
        log(f"[{page['key']}] no public-domain Commons image for '{post['commons']}', trying stock photos")
    import images
    q = post.get("photo_search") or post.get("photo_subject")
    if not q:
        return None, None, None
    for _ in range(3):
        img, credit, pid = images.stock_photo(page, {"photo_search": q}, used)
        if img is None:
            log(f"[{page['key']}] no stock photo for '{q}'")
            return None, None, None
        used.add(pid)
        buf = io.BytesIO()
        img.thumbnail((1080, 1350))
        img.save(buf, "JPEG", quality=90)
        if _subject_ok(buf.getvalue(), post.get("photo_subject") or q):
            return buf.getvalue(), pid, credit
    return None, None, None


def _subject_ok(jpeg, subject):
    ok = _subject_check(jpeg, subject)
    log(f"photo check '{subject}': {'yes' if ok else 'no'}")
    return ok


def _subject_check(jpeg, subject):
    import transform
    from google.genai import types
    try:
        resp, _ = transform.generate(transform._gemini_client(), [
            types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"),
            f"Is a {subject} clearly the main subject of this photo? Answer only YES or NO."],
            types.GenerateContentConfig(temperature=0))
        return "YES" in (resp.text or "").upper()
    except Exception as exc:
        log(f"photo check failed: {str(exc)[:160]}")
        return False


def guess_photo(page, post, used):
    """Stock photo for a guess post, kept only if Gemini confirms the subject is clearly visible."""
    import images
    import transform
    from google.genai import types
    q = post.get("photo_search")
    if not q:
        return None, None
    for _ in range(2):
        img, credit, pid = images.pixabay_photo(page, q, used)
        if img is None:
            return None, None
        used.add(pid)
        buf = io.BytesIO()
        img.thumbnail((1080, 1350))
        img.save(buf, "JPEG", quality=90)
        try:
            resp, _ = transform.generate(transform._gemini_client(), [
                types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"),
                f"Is a {post.get('photo_subject') or q} clearly the main subject of this photo? Answer only YES or NO."],
                types.GenerateContentConfig(temperature=0))
            ok = "YES" in (resp.text or "").upper()
        except Exception:
            ok = False
        if ok:
            return buf.getvalue(), pid
    return None, None


def publish(page_id, token, api, text, photo=None):
    import requests
    if photo:
        r = requests.post(f"https://graph.facebook.com/{api}/{page_id}/photos",
                          data={"message": text, "published": "true", "access_token": token},
                          files={"source": ("guess.jpg", photo, "image/jpeg")}, timeout=120)
    else:
        r = requests.post(f"https://graph.facebook.com/{api}/{page_id}/feed",
                          data={"message": text, "access_token": token}, timeout=60)
    if not r.ok:
        raise RuntimeError(f"{r.status_code} {r.text[:300]}")
    j = r.json()
    return j.get("post_id") or j.get("id")


def comment(obj_id, token, api, text):
    import requests
    r = requests.post(f"https://graph.facebook.com/{api}/{obj_id}/comments",
                      data={"message": text, "access_token": token}, timeout=60)
    if not r.ok:
        raise RuntimeError(f"{r.status_code} {r.text[:200]}")
    return r.json().get("id", "")


def log_sheet(sheet):
    try:
        return sheet.worksheet(LOG_TAB)
    except Exception:
        ws = sheet.add_worksheet(title=LOG_TAB, rows=2, cols=len(LOG_HEADER))
        ws.update(values=[LOG_HEADER], range_name="A1")
        ws.freeze(rows=1)
        return ws


def reveal_text(page, answer):
    lang = (page.get("language") or "").lower()
    lead = "Sagot:" if ("taglish" in lang or "tagalog" in lang) else "Answer:"
    return f"{lead} {answer}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", default="")
    ap.add_argument("--kind", default="")
    ap.add_argument("--check", action="store_true", help="preview: also fact-check")
    ap.add_argument("--save", default="", help="preview of kind photo: save the photo here")
    args = ap.parse_args()
    cfg = load_config()
    ccfg = cfg.get("community") or {}
    now = utcnow()
    pages = all_pages(cfg)
    if args.preview:
        page = next(p for p in pages if p["key"].upper() == args.preview.upper())
        kind = args.kind or pick_kind(page, ccfg, now.astimezone(ZoneInfo(page["timezone"])).date())
        post = write_post(page, kind, [])
        out = {"kind": kind, **post}
        if args.check:
            try:
                out["factcheck"] = fact_check(page, post)
                out["text"] = post["text"]
            except Exception as exc:
                out["factcheck"] = str(exc)[:300]
        if kind == "photo":
            photo, pid_img, credit = real_photo(page, post, set())
            out["photo"] = f"{pid_img} {credit}" if photo else "no fitting photo"
            if photo and args.save:
                open(args.save, "wb").write(photo)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    if not ccfg.get("enabled"):
        return
    reveal_h = float(ccfg.get("reveal_hours", 7))
    due = {p["key"]: due_slot(p, ccfg, now) for p in pages}
    tcfg = ccfg.get("test") or {}
    due_photo = {p["key"]: due_slot(p, {**ccfg, "slots": tcfg.get("photo_slots") or {}}, now) for p in pages}
    due_photo = {k: (("comphoto" + v[0][3:], v[1]) if v else None) for k, v in due_photo.items()}
    due_photo = {k: v for k, v in due_photo.items() if v and test_on(ccfg, k, v[1].date())}
    # cheap exit: no community slot open and no reveal can be due (reveals only run inside 30h after a slot)
    if not any(due.values()) and not due_photo and not any(
            due_slot(p, {**ccfg, "window_hours": reveal_h + 30}, now) for p in pages):
        return
    if not os.environ.get("GOOGLE_REFRESH_TOKEN", "").strip():
        return
    from common import google_creds, open_sheet
    ws = log_sheet(open_sheet(google_creds()))
    rows = ws.get_all_records(expected_headers=LOG_HEADER) if ws.row_count > 1 else []
    api = cfg["graph_api_version"]
    for page in pages:
        page_id = os.environ.get(page["page_id_env"], "").strip()
        token = os.environ.get(page["token_env"], "").strip()
        if not page_id or not token:
            continue
        mine = [r for r in rows if r.get("page") == page["key"]]
        done = {r["slot"] for r in mine}
        # 1) answers for earlier guess/teaser posts
        for r in mine:
            pid, ans = str(r.get("fb_post_id") or ""), str(r.get("answer") or "")
            if not pid or not ans or f"reveal {pid}" in done:
                continue
            try:
                age_h = (now - dt.datetime.fromisoformat(r["posted_at_utc"])).total_seconds() / 3600
            except Exception:
                continue
            if age_h < reveal_h or age_h > reveal_h + 24:
                continue
            try:
                cid = comment(pid, token, api, reveal_text(page, ans))
                note = f"answer comment {cid}"
            except Exception as exc:
                note = f"answer FAILED {str(exc)[:200]}"
            log(f"[{page['key']}] reveal on {pid}: {note}")
            ws.append_row([page["key"], f"reveal {pid}", utcnow().isoformat(timespec="seconds"), "reveal",
                           r.get("topic", ""), "", pid, "", note], value_input_option="RAW")
            done.add(f"reveal {pid}")
        # 2) the text+photo test's photo post
        if page["key"] in due_photo:
            photo_test_post(page, ws, mine, due_photo[page["key"]], page_id, token, api)
        # 3) today's community post
        slot = due[page["key"]]
        if not slot or slot[0] in done:
            continue
        label, start = slot
        if sum(1 for r in mine if r.get("slot") == label + " (failed)") >= 2:
            continue
        kind = pick_kind(page, ccfg, start.date())
        test = test_on(ccfg, page["key"], start.date())
        if test and kind in ("guess", "trust"):  # the test's text post is always text only
            kind = TEST_TEXT_KINDS[start.date().toordinal() % len(TEST_TEXT_KINDS)]
        photo, note = None, ""
        try:
            post = write_post(page, kind, [r.get("topic", "") for r in mine if r.get("topic")])
            if test:
                note = "test:text; " + fact_check(page, post)
            if kind == "guess":
                used = {str(r.get("note", "")).split("photo ")[-1].split(";")[0] for r in mine}
                photo, pid_img = guess_photo(page, post, used)
                if photo is None:  # no clear photo: turn it into a plain teaser instead
                    kind, post = "teaser", write_post(page, "teaser", [r.get("topic", "") for r in mine])
                else:
                    note = f"photo {pid_img}"
            if kind not in ("guess", "teaser"):
                post["answer"] = ""
            fb_id = publish(page_id, token, api, post["text"], photo)
            log(f"[{page['key']}] {label}: community {kind} posted ({fb_id})")
            if test:
                kind = "test-text:" + kind
        except Exception as exc:
            fb_id, label, note = "", label + " (failed)", f"FAILED {str(exc)[:300]}"
            post = locals().get("post") or {"topic": "", "text": "", "answer": ""}
            log(f"[{page['key']}] community post failed: {exc}")
        ws.append_row([page["key"], label, utcnow().isoformat(timespec="seconds"), kind, post.get("topic", ""),
                       post.get("text", ""), fb_id, post.get("answer", "") if fb_id else "", note],
                      value_input_option="RAW")


def photo_test_post(page, ws, mine, slot, page_id, token, api):
    """The test's daily photo post: real photo + short true story/fact + one open question, fact-checked."""
    label, _start = slot
    done = {r["slot"] for r in mine}
    if label in done or sum(1 for r in mine if r.get("slot") == label + " (failed)") >= 2:
        return
    post, note, fb_id = {"topic": "", "text": ""}, "", ""
    try:
        used = {str(r.get("note", "")).split("photo ")[-1].split(";")[0].strip() for r in mine}
        recent = [r.get("topic", "") for r in mine if r.get("topic")]
        for _ in range(2):  # a post whose photo can't be found is rewritten once on a new topic
            post = write_post(page, "photo", recent)
            photo, pid_img, credit = real_photo(page, post, used)
            if photo:
                break
            recent.append(post.get("topic", ""))
        if not photo:
            raise RuntimeError("no fitting real photo found")
        fc = fact_check(page, post)
        text = post["text"] + (f"\n\n{credit}" if credit else "")
        fb_id = publish(page_id, token, api, text, photo)
        note = f"test:photo; photo {pid_img}; {fc}"
        log(f"[{page['key']}] {label}: test photo post ({fb_id})")
    except Exception as exc:
        label, note = label + " (failed)", f"test:photo FAILED {str(exc)[:300]}"
        log(f"[{page['key']}] test photo post failed: {exc}")
    ws.append_row([page["key"], label, utcnow().isoformat(timespec="seconds"), "test-photo", post.get("topic", ""),
                   post.get("text", ""), fb_id, "", note], value_input_option="RAW")


if __name__ == "__main__":
    main()

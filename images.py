"""Image posts: original, branded "info cards" (facts, tips, myths, quotes, questions).

Gemini writes the card for the Page's niche (checking the last posts so topics don't repeat),
Pillow draws it in the Page's brand style (1080x1350, the best size for the Facebook feed),
and it is posted as a photo with a caption. Every post is logged in the "Images" tab.

  python images.py               # post for any Page whose image slot is open now
  python images.py --force PH    # post one card to PH right now
  python images.py --preview PH  # render a card to preview_PH.png without posting
"""
import argparse
import datetime as dt
import json
import os
import re
import textwrap
from pathlib import Path
from zoneinfo import ZoneInfo

from common import ROOT, load_config, log, parse_time, utcnow

W, H = 1080, 1350
FONTS = ROOT / "fonts"
LOG_TAB = "Images"
LOG_HEADER = ["page", "slot", "posted_at_utc", "type", "topic", "headline", "fb_post_id", "note"]

CARD_PROMPT = """You run the Facebook Page "{brand}". Create ONE original image post (an info card)
that people will want to save, share or comment on because it is genuinely useful or interesting.

Niche and angle: {angle}
Audience: {audience}
Language for ALL text: {language}
Card types allowed: {types}
Recent topics already posted (do NOT repeat or closely rephrase any of them):
{recent}

Rules:
- Only well-established facts. Never invent statistics, studies, names, prices, laws or dates.
  If a number is not common knowledge, leave it out.
- No medical, legal or financial advice for individuals; general education only, and say
  "talk to a professional" when it matters.
- No engagement bait ("like if", "share if", "tag someone", "comment YES", "type AMEN").
- Respectful, positive, nothing political, religious, sexual or shocking.
- Card text must be SHORT so it is readable on a phone.

How the algorithm decides (follow this):
Facebook first shows each post to a small test group picked from what the post is "about", and
pushes it wider only if that group stops, saves, comments and shares.
- Make the topic obvious: name it plainly in the headline and the first caption line.
- Pick a non-obvious angle: something most people get wrong, a surprising "why", or a fresh take
  on a familiar thing. Skip anything everyone already knows.
- Frame it broadly so anyone in the audience gets it instantly; where true and relevant, compare
  with something everyone knows (a famous brand, landmark or everyday object).
- Stay inside the page niche.
- "hot_take" cards: one bold opinion you can defend with facts, clearly framed as opinion
  (e.g. "Hot take: ..."), on a harmless debate inside the niche. Never about real people,
  politics, religion, health decisions or specific financial products.
- End the caption with a fair question people will have opinions on. Debate is good;
  insults, negativity and bait are not.

Return JSON with exactly these keys:
"type": one of {types},
"topic": 3-6 word label for this topic (used to avoid repeats),
"tag": small label on top of the card, max 3 words (e.g. "DID YOU KNOW?", "QUICK TIP", "MYTH vs FACT"),
"headline": the main line, max 12 words,
"body": 1-2 sentences, max 40 words (for fact/quote/question; "" for tips/myth),
"bullets": list of 3-5 short items, max 9 words each (for tips; for myth use exactly 2 items:
    "Myth: ..." and "Fact: ..."; [] for other types),
"caption": Facebook caption, 2-4 short lines that add a little more value, ending with a
    genuine question. Max 2 emojis,
"hashtags": 3-5 relevant hashtags,
"image_prompt": a vivid description (40-70 words, in English) of ONE eye-catching, realistic
    editorial-style photo that illustrates this card's topic for this audience. Natural light,
    shallow depth of field, rich but realistic colours. Absolutely NO text, letters, numbers,
    logos, watermarks, brand names or recognisable real people/places in the image,
"photo_search": 2-4 simple English words to find a matching real stock photo
    (e.g. "golden retriever puppy", "sports car engine", "elderly hands holding tea")."""

IMAGE_STYLE = ("Photorealistic, high-end editorial photography, sharp subject, pleasing composition "
               "with the main subject in the upper two thirds of the frame. No text, no letters, "
               "no logos, no watermarks, no brand names.")


PART1_RULES = """

THIS POST IS PART 1 OF A 2-PART STORY (Part 2 posts tomorrow). Pick a topic with enough real substance for two
posts. Part 1 must be satisfying on its own: deliver a real fact or answer, then honestly set up a bigger,
related reveal for Part 2. Never hold back the basic answer just to force a follow. Do NOT write "Part 1" or
any follow line yourself; they are added automatically.
Add one more JSON key: "part2_plan": one sentence (max 30 words) saying exactly what Part 2 will reveal."""

PART2_RULES = """

THIS POST IS PART 2 OF 2. Part 1 (posted yesterday) was: "{prev}". In Part 1 we promised that Part 2 would
reveal: {plan}
Deliver exactly that promise, with a one-line recap of Part 1 at the start so new viewers follow along.
Same niche and rules as above; it must not repeat Part 1. Do NOT write "Part 2" yourself; it is added
automatically."""


def is_taglish(page):
    return "taglish" in str(page["image"].get("language") or page.get("language") or "").lower()


def part_text(cfg, page, card, key):
    """Part-series wording for this page's language (key: 'cta' spoken, 'cta_screen' on screen)."""
    tp = cfg.get("two_part") or {}
    lang = "tl" if is_taglish(page) else "en"
    return str(tp.get(f"{key.split('_')[0]}_{lang}" + ("_screen" if key.endswith("screen") else ""), "")).format(
        brand=page["brand"])


def pick_part(cfg, page, mine, now, preview=False):
    """Decides if this slot is a normal post, a Part 1, or the promised Part 2.
    Returns (None | {"n": 1} | {"n": 2, "prev": headline, "plan": text, "id": fb id})."""
    import random
    tp = cfg.get("two_part") or {}
    if not tp.get("enabled") or page["key"] in (tp.get("skip_pages") or []):
        return None
    if preview:  # previews are normal posts unless PREVIEW_PART=1 or 2 is set
        want = os.environ.get("PREVIEW_PART", "").strip()
        if want == "2":
            return {"n": 2, "prev": "(preview) Part 1 headline", "plan": "(preview) the bigger reveal", "id": "0"}
        return {"n": 1} if want == "1" else None
    done2 = " ".join(str(r.get("note", "")) for r in mine if "part2of:" in str(r.get("note", ""))
                     and "failed" not in str(r.get("slot", "")))
    for r in reversed(mine):
        note = str(r.get("note", ""))
        m = re.search(r"part1:([^;]*)", note)
        if not m or "failed" in str(r.get("slot", "")) or not str(r.get("fb_post_id", "")).strip():
            continue
        if f"part2of:{r['fb_post_id']}" in done2:
            break  # the latest Part 1 already has its Part 2
        try:
            age = now - dt.datetime.fromisoformat(str(r.get("posted_at_utc")).replace("Z", "+00:00"))
        except Exception:
            break
        if age > dt.timedelta(days=tp.get("max_wait_days", 4)):
            break
        if age >= dt.timedelta(hours=tp.get("gap_hours", 18)):
            return {"n": 2, "prev": str(r.get("headline", "")), "plan": m.group(1).strip(), "id": str(r["fb_post_id"])}
        return None  # Part 2 is owed but it's not "tomorrow" yet: normal post now
    return {"n": 1} if random.random() < tp.get("share", 0.2) else None


def part_caption(cfg, page, card, text):
    """Adds 'Part 1 of 2' / 'Part 2 of 2' framing and the follow line to a caption."""
    part = card.get("_part")
    if not part or not text:
        return text
    head = f"Part {part['n']} of 2: "
    if text.startswith(card.get("_series", "\x00") + ": "):
        text = text[len(card["_series"]) + 2:]
        head = f"{card['_series']} - {head}"
    body, sep, tags = text.partition("\n\n#")
    if part["n"] == 1:
        body = body.rstrip() + "\n\n" + part_text(cfg, page, card, "cta")
    else:
        missed = "Hindi mo pa napanood ang Part 1?" if is_taglish(page) else "Missed Part 1?"
        link = f"https://www.facebook.com/{part['id']}" if "_" in part["id"] else f"https://www.facebook.com/reel/{part['id']}"
        body = body.rstrip() + f"\n\n{missed} {link}"
    return head + body + (sep + tags if sep else "")


# ---------------------------------------------------------------- pages
def all_pages(cfg):
    """Reel pages that have an image block, plus image-only pages."""
    pages = [p for p in cfg["pages"] if p.get("image")]
    return pages + cfg.get("image_pages", [])


def image_slots(page, now_utc, window_hours):
    tz = ZoneInfo(page["timezone"])
    now = now_utc.astimezone(tz)
    out = []
    for day_offset in (-1, 0):
        day = (now + dt.timedelta(days=day_offset)).date()
        for slot in page["image"]["slots"]:
            hh, mm = (int(x) for x in slot.split(":"))
            start = dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
            if start <= now < start + dt.timedelta(hours=window_hours):
                out.append("img " + start.strftime("%Y-%m-%d %H:%M"))
    return out


def any_image_due(cfg, now_utc):
    return any(image_slots(p, now_utc, cfg.get("image_window_hours", 5)) for p in all_pages(cfg))


# ---------------------------------------------------------------- content
def write_card(page, recent, trend=None, part=None):
    import transform
    from google.genai import types
    client = transform._gemini_client()
    style = page["image"]
    prompt = CARD_PROMPT.format(
        brand=page["brand"], angle=style.get("angle") or page.get("content_angle", ""),
        audience=page["audience"], language=style.get("language") or page["language"],
        types=", ".join(style.get("types", ["fact", "tips", "myth", "question"])),
        recent="\n".join(f"- {t}" for t in recent[-40:]) or "- (none yet)")
    if page.get("_perf"):
        prompt += "\n\n" + page["_perf"]
    if page.get("_signals") and not part:
        prompt += "\n\n" + page["_signals"]
    if style.get("extra_rules"):
        prompt += ("\n\nPage-specific rules (they override the general rules above where they conflict):\n"
                   + style["extra_rules"])
    if part and part.get("n") == 1:
        prompt += PART1_RULES
    elif part:
        prompt += PART2_RULES.format(prev=part["prev"], plan=part["plan"])
        trend = None  # Part 2 follows its Part 1, not this week's trends
    if trend:
        prompt += ("\n\nBuild THIS card on a topic that is trending in the niche this week: "
                   f"{trend['angle']}" + (f" (hook idea: {trend['hook']})" if trend.get("hook") else "")
                   + ". Use your own words, a stronger hook and one extra insight people did not "
                   "expect. Never copy anyone's wording. If it would break the rules above, ignore it.")
        if trend.get("facts"):
            prompt += ("\nVerified facts for this topic (use ONLY these numbers and claims; say 'Tesla says' "
                       "or 'the company claims' for anything not independently tested): " + trend["facts"])
    data = None
    for _ in range(3):  # occasionally Gemini returns an empty/odd answer - just ask again
        resp, used = transform.generate(client, prompt, types.GenerateContentConfig(
            response_mime_type="application/json", temperature=0.9))
        try:
            data = json.loads(resp.text or "{}")
        except Exception:
            data = {}
        if isinstance(data, list):
            data = data[0] if data and isinstance(data[0], dict) else {}
        if str(data.get("headline", "")).strip() and str(data.get("caption", "")).strip():
            break
        log(f"[{page['key']}] AI card came back incomplete, asking again")
    else:
        raise RuntimeError("AI card missing headline/caption")
    data["bullets"] = [clean(b) for b in (data.get("bullets") or []) if clean(b)][:5]
    tags = data.get("hashtags") or []
    if isinstance(tags, str):
        tags = tags.split()
    data["hashtags"] = [t if t.startswith("#") else f"#{t}" for t in tags][:5]
    data["model"] = used
    if part:
        data["_part"] = dict(part)
        if part.get("n") == 1:
            plan = clean(str(data.get("part2_plan") or "")).replace(";", ",")[:200]
            if not plan:
                data.pop("_part")  # no honest plan for Part 2: post it as a normal stand-alone post
            else:
                data["_part"]["plan"] = plan
    return data


def stock_photo(page, card, used_ids):
    """Free real photo from Pexels (needs PEXELS_API_KEY). Picks a portrait photo for the card's
    search words that this Page hasn't used before. Returns (image, credit, photo_id) or Nones."""
    import io
    import random
    import requests
    from PIL import Image
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    query = str(card.get("photo_search") or "").strip()
    if not query:
        return None, None, None
    if not key:
        return pixabay_photo(page, query, used_ids)
    for q in (query, " ".join(query.split()[:2])):
        try:
            r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": key},
                             params={"query": q, "orientation": "portrait", "per_page": 30},
                             timeout=30)
            r.raise_for_status()
            photos = [p for p in r.json().get("photos", []) if str(p["id"]) not in used_ids]
        except Exception as exc:
            log(f"[{page['key']}] Pexels search failed: {str(exc)[:120]}")
            return None, None, None
        if photos:
            p = random.choice(photos[:12])
            try:
                raw = requests.get(p["src"].get("large2x") or p["src"]["original"], timeout=60).content
                img = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception as exc:
                log(f"[{page['key']}] Pexels image unusable: {str(exc)[:80]}")
                break
            return img, f"Photo: {p.get('photographer', 'Pexels')} / Pexels", str(p["id"])
    return pixabay_photo(page, query, used_ids)


def pixabay_photo(page, query, used_ids):
    """Free real photo from Pixabay (needs PIXABAY_API_KEY). Pixabay asks API users to download
    and re-host images (no hotlinking), which is what posting to Facebook does."""
    import io
    import random
    import requests
    from PIL import Image
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return None, None, None
    for q in (query, " ".join(query.split()[:2])):
        try:
            r = requests.get("https://pixabay.com/api/", timeout=30, params={
                "key": key, "q": q[:100], "image_type": "photo", "orientation": "vertical",
                "safesearch": "true", "per_page": 50, "min_width": 900})
            r.raise_for_status()
            hits = [h for h in r.json().get("hits", []) if f"px{h['id']}" not in used_ids]
        except Exception as exc:
            log(f"[{page['key']}] Pixabay search failed: {str(exc)[:120]}")
            return None, None, None
        random.shuffle(hits)
        for h in hits[:4]:  # a download can come back as a non-image (rate limit/HTML): try the next one
            try:
                raw = requests.get(h["largeImageURL"], timeout=60).content
                img = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception as exc:
                log(f"[{page['key']}] Pixabay image px{h['id']} unusable: {str(exc)[:80]}")
                continue
            return img, f"Image: {h.get('user', 'Pixabay')} / Pixabay", f"px{h['id']}"
    return None, None, None


def photo_fits(page, card, img):
    """Gemini looks at the stock photo: a real photograph that suits the card's topic? Errors -> True."""
    import io
    try:
        import transform
        from google.genai import types
        buf = io.BytesIO()
        small = img.copy()
        small.thumbnail((640, 640))
        small.save(buf, "JPEG", quality=85)
        resp, _ = transform.generate(transform._gemini_client(), [
            types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"),
            f"A Facebook info card for the page '{page['brand']}' is titled: \"{card.get('headline', '')}\". "
            "Is this image a real photograph (not a cartoon, clip art or illustration) that clearly fits that "
            "topic, place, object or era? Answer only YES or NO."],
            types.GenerateContentConfig(temperature=0))
        return "YES" in (resp.text or "").upper()
    except Exception as exc:
        log(f"[{page['key']}] photo check skipped ({str(exc)[:80]})")
        return True


def generate_photo(page, card, cfg):
    """Paid Gemini image model -> PIL image (4:5). Uses its own key (GEMINI_IMAGE_API_KEY) so the
    free text/voice key stays on the free tier. Returns (image, model) or (None, reason)."""
    import base64
    import io
    from PIL import Image
    key = os.environ.get("GEMINI_IMAGE_API_KEY", "").strip()
    if not key:
        return None, "no image key"
    prompt = str(card.get("image_prompt") or "").strip()
    if not prompt:
        return None, "no image prompt"
    from google import genai
    import transform
    client = genai.Client(api_key=key)
    last = ""
    for model in cfg.get("image_models", ["gemini-nano-banana-2.1"]):
        try:
            it = transform.with_retry(lambda: client.interactions.create(
                model=model, input=f"{prompt}\n\n{IMAGE_STYLE}",
                response_format={"type": "image", "mime_type": "image/jpeg",
                                 "aspect_ratio": "4:5", "image_size": "1K"}), tries=3)
            data = it.output_image.data
            raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
            return Image.open(io.BytesIO(raw)).convert("RGB"), model
        except Exception as exc:
            last = f"{model}: {str(exc)[:160]}"
            log(f"[{page['key']}] image model {model} failed: {str(exc)[:160]}")
    return None, last


def clean(text):
    """Strip emojis/symbols the fonts can't draw; keep normal punctuation and accents."""
    keep = "’‘“”–—…•·"
    text = "".join(ch for ch in str(text) if ord(ch) < 0x2000 or ch in keep)
    return re.sub(r"\s+", " ", text).strip().strip('"')


# ---------------------------------------------------------------- drawing
def font(name, size):
    from PIL import ImageFont
    return ImageFont.truetype(str(FONTS / name), size)


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def wrap(draw, text, fnt, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=fnt) <= width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit(draw, text, fname, width, max_lines, sizes):
    """Largest font size where text fits in max_lines."""
    for size in sizes:
        f = font(fname, size)
        lines = wrap(draw, text, f, width)
        if len(lines) <= max_lines:
            return f, lines
    f = font(fname, sizes[-1])
    return f, wrap(draw, text, f, width)[:max_lines]


def draw_background(img, theme):
    from PIL import Image, ImageDraw
    top, bottom = hex_rgb(theme["bg_top"]), hex_rgb(theme["bg_bottom"])
    grad = Image.new("RGB", (1, H))
    for y in range(H):
        t = y / (H - 1)
        grad.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    img.paste(grad.resize((W, H)))
    deco = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(deco)
    acc = hex_rgb(theme["accent"])
    motif = theme.get("motif", "circles")
    if motif == "stripes":
        for x in range(-H, W, 120):
            d.line([(x, H), (x + H, 0)], fill=acc + (14,), width=34)
    elif motif == "dots":
        for y in range(40, H, 70):
            for x in range(40 + (y // 70 % 2) * 35, W, 70):
                d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=acc + (22,))
    else:
        d.ellipse([W - 420, -260, W + 260, 420], fill=acc + (30,))
        d.ellipse([-300, H - 380, 360, H + 280], fill=acc + (22,))
    img.paste(deco, (0, 0), deco)


def _cover(photo, w, h):
    """Scale+crop a photo to fill w x h, keeping the top (subject) area."""
    from PIL import Image
    s = max(w / photo.width, h / photo.height)
    p = photo.resize((int(photo.width * s) + 1, int(photo.height * s) + 1), Image.LANCZOS)
    left = (p.width - w) // 2
    top = max(0, min(int((p.height - h) * 0.3), p.height - h))
    return p.crop((left, top, left + w, top + h))


def render_card(page, card, out_path, photo=None):
    from PIL import Image, ImageDraw
    th = page["image"]["theme"]
    img = Image.new("RGB", (W, H))
    draw_background(img, th)
    d = ImageDraw.Draw(img)
    fg, acc, muted = hex_rgb(th["text"]), hex_rgb(th["accent"]), hex_rgb(th.get("muted", th["text"]))
    on_acc = hex_rgb(th.get("on_accent", "#FFFFFF"))
    margin, width = 90, W - 180

    if photo is not None:
        # ---- photo layout: AI photo fills the card, text sits on a brand-coloured panel below
        img.paste(_cover(photo, W, H), (0, 0))
        card = dict(card, bullets=(card.get("bullets") or [])[:3])  # keep the photo visible
        avail = 600
        for hmax in range(88, 50, -6):
            ops, y, body_size = _layout(d, card, th, fg, muted, margin, width, hmax, avail=avail)
            if body_size >= 40 and y <= avail:
                break
        panel_top = H - 190 - y - 64
        shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shade)
        for i in range(140):  # soft shadow above the panel so the edge reads on any photo
            sd.line([(0, panel_top - 140 + i), (W, panel_top - 140 + i)], fill=(0, 0, 0, int(i * 0.6)))
        sd.rounded_rectangle([28, panel_top, W - 28, H - 28], 44,
                             fill=hex_rgb(th.get("panel") or th["bg_top"]) + (252,))
        img.paste(shade, (0, 0), shade)
        d = ImageDraw.Draw(img)
        off = panel_top + 56
    else:
        # panel
        if th.get("panel"):
            panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(panel).rounded_rectangle([50, 60, W - 50, H - 200], 48,
                                                    fill=hex_rgb(th["panel"]) + (235,))
            img.paste(panel, (0, 0), panel)
            d = ImageDraw.Draw(img)

        # ---- layout first (measure), then draw centred between the top and the footer
        for hmax in range(112, 56, -8):  # shrink the headline until the body text stays readable
            ops, y, body_size = _layout(d, card, th, fg, muted, margin, width, hmax)
            if body_size >= 42:
                break
        top_limit, bottom_limit = 120, H - 230
        off = top_limit + max(0, (bottom_limit - top_limit - y) // 2)
    for op in ops:
        kind, oy = op[0], op[1] + off
        if kind == "tag":
            tw = d.textlength(op[2], font=op[3])
            d.rounded_rectangle([margin, oy, margin + tw + 68, oy + 80], 40, fill=acc)
            d.text((margin + 34, oy + 40), op[2], font=op[3], fill=on_acc, anchor="lm")
        elif kind == "text":
            d.text((op[5], oy), op[2], font=op[3], fill=op[4])
        elif kind == "bar":
            d.rectangle([margin, oy, margin + 120, oy + 10], fill=acc)
        elif kind == "dot":
            d.ellipse([margin + 4, oy - 13, margin + 30, oy + 13], fill=acc)

    _footer(img, page, th, fg, muted, margin)
    img.save(out_path, "PNG", optimize=True)
    return out_path


def _layout(d, card, th, fg, muted, margin, width, hmax, avail=None):
    ops, y, body_size = [], 0, 99
    tag = clean(card.get("tag") or "").upper()[:26]
    if tag:
        tf = font(th["tag_font"], 42)
        ops.append(("tag", y, tag, tf))
        y += 132

    head = clean(card["headline"])
    if th.get("upper_headline"):
        head = head.upper()
    hf, hlines = fit(d, head, th["title_font"], width, 4, list(range(hmax, 42, -4)) or [hmax])
    lh = int(hf.size * th.get("line_height", 1.12))
    for line in hlines:
        ops.append(("text", y, line, hf, fg, margin))
        y += lh
    y += 36
    ops.append(("bar", y))
    y += 60

    top_limit, bottom_limit = 120, H - 230
    room = (avail if avail else bottom_limit - top_limit) - y
    bullets = card.get("bullets") or []
    if bullets:
        for size in range(56, 30, -2):
            bf = font(th["body_font"], size)
            blocks = [wrap(d, clean(b), bf, width - 70) for b in bullets]
            need = sum(len(b) for b in blocks) * int(size * 1.3) + (len(blocks) - 1) * 30
            if need <= room:
                break
        for b in blocks:
            ops.append(("dot", y + int(bf.size * 0.62)))
            for line in b:
                ops.append(("text", y, line, bf, fg, margin + 62))
                y += int(bf.size * 1.3)
            y += 30
        y -= 30
    else:
        body = clean(card.get("body") or "")
        if body:
            for size in range(58, 30, -2):
                bf = font(th["body_font"], size)
                lines = wrap(d, body, bf, width)
                if len(lines) * int(size * 1.38) <= room:
                    break
            for line in lines:
                ops.append(("text", y, line, bf, muted, margin))
                y += int(bf.size * 1.38)
    if bullets or card.get("body"):
        body_size = bf.size
    return ops, y, body_size


def _footer(img, page, th, fg, muted, margin):
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(img)
    fy = H - 150
    x = margin
    mono = page["image"].get("monogram") or "".join(w[0] for w in page["brand"].split()[:2]).upper()
    acc, on_acc = hex_rgb(th["accent"]), hex_rgb(th.get("on_accent", "#FFFFFF"))
    d.ellipse([x, fy - 2, x + 104, fy + 102], fill=acc)
    d.text((x + 52, fy + 50), mono, font=font(th["tag_font"], 44 if len(mono) < 3 else 34),
           fill=on_acc, anchor="mm")
    x += 128
    d.text((x, fy + 6), page["brand"], font=font(th["title_font"], 46), fill=fg)
    d.text((x, fy + 64), clean(page["image"].get("footer", "")), font=font(th["body_font"], 30),
           fill=muted)


# ---------------------------------------------------------------- facebook
def post_photo(page_id, token, path, message, api_ver):
    import requests
    with open(path, "rb") as fh:
        r = requests.post(f"https://graph.facebook.com/{api_ver}/{page_id}/photos",
                          data={"message": message, "published": "true", "access_token": token},
                          files={"source": ("card.png", fh, "image/png")}, timeout=120)
    if not r.ok:
        raise RuntimeError(f"Photo post failed: {r.status_code} {r.text[:300]}")
    j = r.json()
    return j.get("post_id") or j.get("id")


# ---------------------------------------------------------------- log sheet
def log_sheet(sheet):
    try:
        return sheet.worksheet(LOG_TAB)
    except Exception:
        ws = sheet.add_worksheet(title=LOG_TAB, rows=2, cols=len(LOG_HEADER))
        ws.update(values=[LOG_HEADER], range_name="A1")
        ws.freeze(rows=1)
        return ws


# ---------------------------------------------------------------- photo reels
def photo_posts_on(cfg, page):
    """Photo cards on/off: "photo_posts" in config.json (top level), overridable in a page's image block."""
    return bool(page["image"].get("photo_posts", cfg.get("photo_posts", True)))

def reel_due(page, label):
    """Photo pages also post a short Reel (Meta's monetization waitlist needs 3+ Reels / 90 days):
    on the page's reel_days (0=Mon .. 6=Sun, local time), from the LAST image slot of that day."""
    days = page["image"].get("reel_days") or []
    m = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})", label)
    if not days or not m or "manual" in label:
        return False
    day = dt.date.fromisoformat(m.group(1))
    last = m.group(2) == sorted(page["image"]["slots"])[-1]
    return day.weekday() in days and (page["image"].get("reel_all_slots") or last)


def voice_text(page, card):
    parts = [clean(card["headline"]).rstrip(".!?") + "."]
    body = clean(card.get("body") or "")
    if body:
        parts.append(body)
    for b in card.get("bullets") or []:
        parts.append(clean(b).rstrip(".") + ".")
    if card.get("_part", {}).get("n") == 1 and card.get("_part_cta"):
        parts.append(card["_part_cta"])
    else:
        parts.append(page.get("follow_line") or page["image"].get("reel_outro") or f"Follow {page['brand']} for more.")
    return " ".join(parts)


def make_photo_reel(page, card, png_path, out_mp4):
    """1080x1920 Reel: the branded card over a blurred copy of itself, slow zoom, AI voiceover."""
    import subprocess
    import tempfile
    from PIL import Image, ImageEnhance, ImageFilter
    import transform
    work = Path(tempfile.mkdtemp(prefix="preel_"))
    wav = work / "voice.wav"
    secs = transform.speak(voice_text(page, card), page, wav)
    dur = min(max(secs + 1.2, 7.0), 60.0)
    cardimg = Image.open(png_path).convert("RGB")
    bg = _cover(cardimg, 1080, 1920).filter(ImageFilter.GaussianBlur(40))
    bg = ImageEnhance.Brightness(bg).enhance(0.55)
    bg.paste(cardimg, (0, (1920 - cardimg.height) // 2))
    frame = work / "frame.png"
    bg.resize((1296, 2304)).save(frame)  # extra pixels so the zoom stays sharp
    frames = int(dur * 30)
    vf = (f"zoompan=z='min(1+0.06*on/{frames},1.06)':d={frames}:"
          "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(frame), "-i", str(wav), "-vf", vf,
           "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-c:a", "aac", "-b:a", "128k", "-af", f"apad=whole_dur={dur:.2f}", "-t", f"{dur:.2f}",
           "-movflags", "+faststart", str(out_mp4)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {res.stderr[-600:]}")
    return dur


def make_reel(page, card, png_path, out_mp4, rows):
    """Explainer Reel (new multi-clip edit) when reel_mode is 'explainer'; static photo-Reel otherwise
    or as a fallback. Returns (caption or None, note)."""
    if page["image"].get("reel_mode") == "explainer":
        try:
            import explainer
            used = {m for r in rows if r.get("page") == page["key"]
                    for m in re.findall(r"(?:pv|pxv)\d+", r.get("note", ""))}
            _, msg, ids = explainer.make(page, card, out_mp4, used)
            return msg, "explainer " + " ".join(ids)
        except Exception as exc:
            log(f"[{page['key']}] explainer failed, using photo reel: {str(exc)[:200]}")
    make_photo_reel(page, card, png_path, out_mp4)
    return None, "photo"


PUBLISHED_FOLDER = "Reels Autoposter - Published"


def save_published(page, mp4, card, caption, video_id, rnote, strict=False, extra=None):
    """Keeps a copy of every original Reel we published (mp4 + .json sidecar) in the Drive folder
    "Reels Autoposter - Published" so other platforms (YouTube, Instagram, ...) can reuse it.
    Bought 'pack' Reels never come through here. Never raises, unless strict (YouTube-only pages, where this
    copy IS the post)."""
    try:
        from common import drive_service, google_creds, upload_render
        drive = drive_service(google_creds())
        q = (f"name='{PUBLISHED_FOLDER}' and mimeType='application/vnd.google-apps.folder' "
             "and trashed=false and 'me' in owners")
        found = drive.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
        folder = found[0]["id"] if found else drive.files().create(
            body={"name": PUBLISHED_FOLDER, "mimeType": "application/vnd.google-apps.folder"},
            fields="id").execute()["id"]
        stem = f"{page['key']}_{utcnow():%Y%m%d_%H%M}_{video_id}"
        meta = {
            "source": "original",
            "page": page["key"], "brand": page["brand"], "language": page.get("language", ""),
            "kind": "explainer" if str(rnote).startswith("explainer") else "photo_reel",
            "title": clean(card.get("headline", "")), "topic": clean(card.get("topic", "")),
            "type": card.get("type", ""), "series": card.get("_series", ""),
            "part": (card.get("_part") or {}).get("n", 0),
            "caption": caption, "hashtags": card.get("hashtags", []),
            "sources": card.get("_sources", []), "fact_checked": bool(card.get("_fc")),
            "posted_at_utc": utcnow().isoformat(timespec="seconds"),
            "fb_video_id": "" if page.get("youtube_only") else video_id,
            "youtube_only": bool(page.get("youtube_only")),
        }
        meta.update(extra or {})  # hook tests: hook_test_id, hook_variant, hook_style
        side = Path(f"/tmp/{stem}.json")
        side.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        upload_render(drive, mp4, stem + ".mp4", folder)
        upload_render(drive, side, stem + ".json", folder, mime="application/json")
        log(f"[{page['key']}] saved published copy {stem}")
        return "; saved"
    except Exception as exc:
        log(f"[{page['key']}] could not save published copy: {str(exc)[:150]}")
        if strict:
            raise
        return "; save FAILED"


def post_hook_variant(page, cfg, ws, mine, label, now, page_id, token):
    """Posts a queued hook-test variant in this slot. True when one was posted (the slot is then done)."""
    import hooktest
    if not hooktest.enabled(page):
        return False
    found = hooktest.next_due(ws.spreadsheet, page, label, now)
    if not found:
        return False
    hws, row = found
    vid, state, mp4 = hooktest.post_queued(ws.spreadsheet, page, cfg, hws, row, label, page_id, token)
    first = next((r for r in hooktest._rows(hws) if r["test_id"] == row["test_id"] and r["variant"] == "A"), {})
    src = next((r for r in mine if str(r.get("fb_post_id")) == str(first.get("fb_post_id"))), {})
    note = (f"hooktest:{row['test_id']} {row['variant']} hook:{row['style']}; reel-only {state} "
            f"(hook test variant of {first.get('fb_post_id', '?')})")
    try:
        hooktest.copy_sidecar(first.get("fb_post_id"), mp4, vid, {
            "hook_test_id": row["test_id"], "hook_variant": row["variant"], "hook_style": row["style"]})
        note += "; saved"
    except Exception as exc:
        log(f"[{page['key']}] could not save published copy of hook variant: {str(exc)[:150]}")
        note += "; save FAILED"
    ws.append_row([page["key"], label, utcnow().isoformat(timespec="seconds"), src.get("type", ""),
                   src.get("topic", row["topic"]), src.get("headline", row["hook"]), vid, note],
                  value_input_option="RAW")
    log(f"[{page['key']}] {label}: posted hook test variant {row['variant']} ({row['style']}: {row['hook']}) {vid}")
    return True


def with_preview_overrides(page):
    """A page's "preview_overrides" (top-level keys and image.* keys) apply ONLY to preview runs, so a new style
    can be tried on a live page without anything public changing until it is approved and moved into the page."""
    ov = page.get("image", {}).get("preview_overrides") or {}
    if not ov:
        return page
    img = dict(page["image"], **(ov.get("image") or {}))
    if "theme" in (ov.get("image") or {}):
        img["theme"] = dict(page["image"].get("theme") or {}, **ov["image"]["theme"])
    out = dict(page, **{k: v for k, v in ov.items() if k != "image"})
    out["image"] = img
    log(f"[{page['key']}] preview: using preview_overrides ({', '.join(sorted(set(ov) | set(ov.get('image') or {})))})")
    return out


def scripted_series(page):
    """Pre-written episode series for a page (image.scripted = a JSON path, or a list of paths run one after another).
    While it is set, the page's slots post ONLY these episodes, in order, from each series' start_date."""
    paths = page["image"].get("scripted")
    if not paths:
        return None
    out = []
    for path in ([paths] if isinstance(paths, str) else paths):
        with open(ROOT / path, encoding="utf-8") as fh:
            out.append(json.load(fh))
    return out


def next_episode(series, mine, now):
    """The first episode not yet posted (posted = a log row with 'ep:<tag> <n>' and a post id, slot not failed).
    None before start_date or when the series is done."""
    tag = series.get("tag") or re.sub(r"[^a-z0-9]+", "_", series["name"].lower()).strip("_")
    done = set()
    for r in mine:
        m = re.search(rf"ep:{tag} (\d+)", str(r.get("note", "")))
        if m and r.get("fb_post_id") and "failed" not in str(r.get("slot", "")):
            done.add(int(m.group(1)))
    if series.get("start_date") and now.date() < dt.date.fromisoformat(series["start_date"]):
        return None, tag
    return next((e for e in series["episodes"] if e["n"] not in done), None), tag


def scripted_card(page, series, ep):
    """A card + finished script from a pre-written episode (the script is used as written, no Gemini rewrite)."""
    n_all = len(series["episodes"])
    script = {"hook": ep["hook"], "hook_style": "scripted", "scenes": [dict(s) for s in ep["scenes"]],
              "caption": ep["caption"], "hashtags": ep["hashtags"], "total": 0, "timeline": []}
    return {"type": "tips", "topic": ep["topic"], "headline": ep["hook"], "body": ep["headline"],
            "bullets": [str((s.get("card") or {}).get("title", "")) for s in ep["scenes"][1:4]],
            "caption": ep["caption"], "hashtags": ep["hashtags"], "model": "scripted",
            "_series": series.get("caption_prefix") or f"{series['name']} Ep {ep['n']}/{n_all}", "_script": script,
            "_fc_context": series.get("fact_check_context", "")}


def process(page, cfg, ws, rows, now, force=False, preview=False):
    if preview:
        page = with_preview_overrides(page)
    page_id = os.environ.get(page["page_id_env"], "").strip()
    token = os.environ.get(page["token_env"], "").strip()
    yt_only = bool(page.get("youtube_only"))  # no Facebook page: the Reel only goes to the Published folder
    if not preview and not yt_only and (not page_id or not token):
        log(f"[{page['key']}] no Page ID/token secret yet, skipping images")
        return
    mine = [r for r in rows if r.get("page") == page["key"]]
    done = {r["slot"] for r in mine}
    if force or preview:
        label = "img manual " + now.astimezone(ZoneInfo(page["timezone"])).strftime("%Y-%m-%d %H:%M")
    else:
        due = [s for s in image_slots(page, now, cfg.get("image_window_hours", 5)) if s not in done]
        if not due:
            return
        label = due[0]
    all_series = scripted_series(page)
    if all_series is not None:
        m = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})", label)  # the slot's own date, not the run time
        slot_day = (dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}:{m.group(3)}").replace(
            tzinfo=ZoneInfo(page["timezone"])) if m else now.astimezone(ZoneInfo(page["timezone"])))
        ep = None
        for series in all_series:  # the first series with an episode left; a later one waits for its start_date
            ep, tag = next_episode(series, mine, slot_day)
            if ep is not None or (series.get("start_date") and slot_day.date() < dt.date.fromisoformat(series["start_date"])):
                break
        if ep is None:
            log(f"[{page['key']}] {label}: scripted series not started or all finished; nothing posted")
            return
        return process_scripted(page, cfg, ws, label, series, ep, tag, preview, page_id, token)
    if not preview and not yt_only and not force:
        try:  # a hook-test variant waiting for this slot is posted instead of a new Reel (no extra Gemini cost)
            if post_hook_variant(page, cfg, ws, mine, label, now, page_id, token):
                return
        except Exception as exc:
            log(f"[{page['key']}] hook test variant not posted ({str(exc)[:160]}); making a new Reel instead")
    recent = [r["topic"] for r in mine if r.get("topic")]
    # about 1 in 3 posts builds on this week's trend research (each trend used once per page)
    import random
    used_trends = " ".join(r.get("note", "") for r in mine)
    fresh = [t for t in (page.get("_trends") or [])
             if t.get("angle") and f"trend:{t['angle'][:40]}" not in used_trends]
    hot = [t for t in fresh if t.get("priority")]  # breaking news: used at the next slot, no dice roll
    trend = hot[0] if hot else (
        random.choice(fresh) if fresh and (preview or random.random() < cfg.get("trend_share", 0.35)) else None)
    part = pick_part(cfg, page, mine, now, preview)
    card = write_card(page, recent, trend, part)
    if card.get("_part"):
        card["_part_cta"] = part_text(cfg, page, card, "cta")
        card["_part_screen"] = part_text(cfg, page, card, "cta_screen")
        log(f"[{page['key']}] two-part series: Part {card['_part']['n']} ({card['_part'].get('plan', '')[:80]})")
    if trend and trend.get("facts"):
        card["_facts"] = trend["facts"]
    series = (cfg.get("series") or {}).get(page["key"])
    if series and card.get("type") in series.get("types", []):
        n = 1 + sum(1 for r in mine if "series:" in str(r.get("note", "")) and "failed" not in str(r.get("slot", "")))
        card["_series"] = f"{series['name']} #{n}"
        card["caption"] = f"{card['_series']}: " + card["caption"].strip()
    if page["image"].get("fact_check"):
        import factcheck
        card["_fc"] = factcheck.check_card(page, card)  # raises (no post) when the core claim is false
    out = Path(f"preview_{page['key']}.png") if preview else Path(f"/tmp/card_{page['key']}.png")
    # photo source order: free real stock photo -> paid AI photo (if a key is set) -> text design
    used = {m for r in mine for m in re.findall(r"pexels:(px\d+|\d+)", r.get("note", ""))}
    photo, credit, pid = stock_photo(page, card, used)
    for _ in range(2):  # a stock hit can be off-topic or a cartoon: let Gemini look, try another once
        if photo is None or photo_fits(page, card, photo):
            break
        log(f"[{page['key']}] stock photo {pid} does not fit the card, trying another")
        used.add(str(pid))
        photo, credit, pid = stock_photo(page, card, used)
    else:
        if photo is not None and not photo_fits(page, card, photo):
            photo = None
    if photo is not None:
        card["photo"], card["credit"] = f"pexels:{pid}", credit
        try:  # the checked photo doubles as a fallback still for Reel scenes without a fitting clip
            still = Path(f"/tmp/still_{page['key']}.jpg")
            photo.convert("RGB").save(still, "JPEG", quality=92)
            card["_still"] = str(still)
        except Exception as exc:
            log(f"[{page['key']}] could not keep the photo as a still: {str(exc)[:80]}")
    else:
        photo, photo_info = generate_photo(page, card, cfg)
        card["photo"] = photo_info if photo is not None else f"no photo ({photo_info})"
    render_card(page, card, out, photo=photo)
    if preview:
        print(json.dumps(card, ensure_ascii=False, indent=1))
        if os.environ.get("GOOGLE_REFRESH_TOKEN"):
            from common import drive_service, google_creds, render_folder_id, upload_render
            drive = drive_service(google_creds())
            _, link = upload_render(drive, out, f"preview_{page['key']}_{utcnow():%Y%m%d_%H%M}.png",
                                    render_folder_id(drive), mime="image/png")
            log(f"[{page['key']}] preview card: {link}")
            if page["image"].get("reel_days"):
                mp4 = Path(f"preview_{page['key']}.mp4")
                import hooktest
                if hooktest.enabled(page) and not card.get("_part"):
                    page = dict(page, _hook_test=True, _hook_first=hooktest.STYLE_NAMES[0])
                rmsg, rnote = make_reel(page, card, out, mp4, rows)
                for v in (card.get("_hook_variants") or [])[1:]:  # hook test preview: the other openings too
                    _, vlink = upload_render(drive, Path(v["mp4"]), f"preview_{page['key']}_hook_{v['style']}_"
                                             f"{utcnow():%Y%m%d_%H%M}.mp4", render_folder_id(drive))
                    log(f"[{page['key']}] preview hook variant {v['style']} ({v['hook']}): {vlink}")
                log(f"[{page['key']}] preview reel type: {rnote}; caption: {(rmsg or '')[:200]}")
                try:
                    import explainer
                    sheet_png, small = Path(f"preview_{page['key']}_sheet.png"), Path(f"preview_{page['key']}_small.mp4")
                    explainer.contact_sheet(mp4, sheet_png, small)
                    for f, mime in ((sheet_png, "image/png"), (small, "video/mp4")):
                        upload_render(drive, f, f"{f.stem}_{utcnow():%Y%m%d_%H%M}{f.suffix}",
                                      render_folder_id(drive), mime=mime)
                except Exception as exc:
                    log(f"[{page['key']}] preview QA files failed: {exc}")
                _, link = upload_render(drive, mp4, f"preview_{page['key']}_reel_{utcnow():%Y%m%d_%H%M}.mp4",
                                        render_folder_id(drive))
                log(f"[{page['key']}] preview reel: {link}")
        return
    message = card["caption"].strip() + ("\n\n" + " ".join(card["hashtags"]) if card["hashtags"] else "")
    message = part_caption(cfg, page, card, message)
    try:
        post_id, note = "", ""
        if yt_only:
            # YouTube-only brand: make the Reel and save it with its sidecar; shorts-crossposter uploads it
            mp4 = Path(f"/tmp/reel_{page['key']}.mp4")
            rmsg, rnote = make_reel(page, card, out, mp4, rows)
            if rmsg and card.get("_series") and not rmsg.startswith(card["_series"]):
                rmsg = f"{card['_series']}: {rmsg}"
            post_id = f"yt{utcnow():%Y%m%d%H%M}"
            note = f"text {card['model']}; youtube-only ({rnote})"
            note += save_published(page, mp4, card, rmsg or message, post_id, rnote, strict=True)
            log(f"[{page['key']}] {label}: YouTube-only Reel saved '{card['headline']}'")
        elif not photo_posts_on(cfg, page):
            # Reels-only mode: the slot's post is the explainer Reel; the photo card is only a fallback
            try:
                from autopost import publish_reel
                import hooktest
                mp4 = Path(f"/tmp/reel_{page['key']}.mp4")
                testing = (hooktest.starts_test(page, label) and not card.get("_part")  # two-part series: no hook test
                           and not hooktest.has_queued(ws.spreadsheet, page))  # one test at a time per page
                if testing:
                    page = dict(page, _hook_test=True, _hook_first=hooktest.first_style(ws.spreadsheet, page))
                rmsg, rnote = make_reel(page, card, out, mp4, rows)
                if rmsg and card.get("_series") and not rmsg.startswith(card["_series"]):
                    rmsg = f"{card['_series']}: {rmsg}"
                rmsg = part_caption(cfg, page, card, rmsg)
                vid, state = publish_reel(page_id, token, mp4, rmsg or message, cfg["graph_api_version"])
                post_id = vid
                note = f"text {card['model']}; reel-only {state} ({rnote})"
                extra = None
                variants = card.get("_hook_variants") or []
                if testing and len(variants) > 1 and rnote.startswith("explainer"):
                    try:
                        tid, letter = hooktest.queue(ws.spreadsheet, page, card, variants, variants[0]["style"],
                                                     vid, label, rmsg or message, float(variants[0]["secs"]))
                        extra = {"hook_test_id": tid, "hook_variant": letter, "hook_style": variants[0]["style"]}
                        note += f"; hooktest:{tid} {letter}"
                    except Exception as hexc:
                        log(f"[{page['key']}] hook test not queued: {str(hexc)[:160]}")
                note += save_published(page, mp4, card, rmsg or message, vid, rnote, extra=extra)
                log(f"[{page['key']}] {label}: posted reel {vid} ({state}) '{card['headline']}'")
            except Exception as rexc:
                note = f"reel-only FAILED {str(rexc)[:150]}; "
                log(f"[{page['key']}] reel-only post failed, posting the photo card instead: {rexc}")
        if not post_id:
            post_id = post_photo(page_id, token, out, message, cfg["graph_api_version"])
            note += f"text {card['model']}; photo {card['photo']}"
            log(f"[{page['key']}] {label}: posted image '{card['headline']}' ({post_id})")
            if photo_posts_on(cfg, page) and reel_due(page, label):
                try:
                    from autopost import publish_reel
                    mp4 = Path(f"/tmp/reel_{page['key']}.mp4")
                    rmsg, rnote = make_reel(page, card, out, mp4, rows)
                    vid, state = publish_reel(page_id, token, mp4, rmsg or message, cfg["graph_api_version"])
                    note += f"; reel {vid} {state} ({rnote})"
                    log(f"[{page['key']}] {label}: posted photo reel {vid} ({state})")
                except Exception as rexc:
                    note += f"; reel FAILED {str(rexc)[:150]}"
                    log(f"[{page['key']}] photo reel failed: {rexc}")
        if trend:
            note += f"; trend:{trend['angle'][:40]}"
        if card.get("_series"):
            note += f"; series:{card['_series']}"
        if card.get("_part", {}).get("n") == 1:
            note += f"; part1:{card['_part']['plan']}"
        elif card.get("_part"):
            note += f"; part2of:{card['_part']['id']}"
        if card.get("_fc"):
            note += f"; {card['_fc']}"
    except Exception as exc:
        post_id, note = "", str(exc)[:400]
        log(f"[{page['key']}] {label}: image post FAILED: {exc}")
        label += " (failed)"  # so the next hourly run in the same window tries again
    ws.append_row([page["key"], label, utcnow().isoformat(timespec="seconds"), card.get("type", ""),
                   clean(card.get("topic", "")), clean(card["headline"]), post_id, note],
                  value_input_option="RAW")


def process_scripted(page, cfg, ws, label, series, ep, tag, preview=False, page_id="", token=""):
    """Posts one pre-written episode as an explainer Reel. Never falls back to a photo card: on a render or QA
    error the slot is marked failed and retried in the next run; a fact-check hold skips the day (logged)."""
    card = scripted_card(page, series, ep)
    out = Path(f"preview_{page['key']}.png") if preview else Path(f"/tmp/card_{page['key']}.png")
    render_card(page, card, out, photo=None)
    mp4 = Path(f"preview_{page['key']}.mp4") if preview else Path(f"/tmp/reel_{page['key']}.mp4")
    post_id, note = "", f"ep:{tag} {ep['n']}; series:{card['_series']}; "
    try:
        import explainer
        _, msg, ids = explainer.make(page, card, mp4)
        rnote = "explainer " + " ".join(ids)
        msg = f"{card['_series']}: {msg}"
        if preview:
            from common import drive_service, google_creds, render_folder_id, upload_render
            drive = drive_service(google_creds())
            _, link = upload_render(drive, mp4, f"preview_{page['key']}_ep{ep['n']}_{utcnow():%Y%m%d_%H%M}.mp4",
                                    render_folder_id(drive))
            log(f"[{page['key']}] preview episode {ep['n']}: {link}\ncaption: {msg}")
            return
        from autopost import publish_reel
        vid, state = publish_reel(page_id, token, mp4, msg, cfg["graph_api_version"])
        post_id = vid
        note += f"text scripted; reel-only {state} ({rnote})"
        note += save_published(page, mp4, card, msg, vid, rnote)
        log(f"[{page['key']}] {label}: posted episode {ep['n']} reel {vid} ({state}) '{ep['hook']}'")
    except Exception as exc:
        if "fact-check" in str(exc):
            note += f"HOLD (not posted, episode waits for a fix): {str(exc)[:300]}"
            log(f"[{page['key']}] {label}: episode {ep['n']} held by fact-check: {exc}")
        else:
            note += f"FAILED {str(exc)[:300]}"
            log(f"[{page['key']}] {label}: episode {ep['n']} FAILED: {exc}")
            label += " (failed)"  # retried in the next run of the same window
        if preview:
            raise
    ws.append_row([page["key"], label, utcnow().isoformat(timespec="seconds"), card.get("type", ""),
                   clean(card.get("topic", "")), clean(card["headline"]), post_id, note],
                  value_input_option="RAW")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", default="")
    ap.add_argument("--preview", default="")
    ap.add_argument("--precheck", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    now = utcnow()
    if args.precheck:
        due = any_image_due(cfg, now) and bool(os.environ.get("GOOGLE_REFRESH_TOKEN", "").strip())
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write(f"due={'true' if due else 'false'}\n")
        log(f"Precheck: an image slot is {'OPEN' if due else 'closed'}")
        return
    only = (args.force or args.preview).strip().upper()
    only_keys = {k.strip() for k in only.split(",") if k.strip()}
    if not only and not any_image_due(cfg, now):
        log("No image slot open")
        return
    if not os.environ.get("GOOGLE_REFRESH_TOKEN", "").strip():
        log("Setup not finished (Google secrets missing)")
        return
    from common import drive_service, google_creds, latest_trends, open_sheet
    creds = google_creds()
    sheet = open_sheet(creds)
    ws = log_sheet(sheet)
    rows = ws.get_all_records(expected_headers=LOG_HEADER) if ws.row_count > 1 else []
    drive = drive_service(creds)
    trends = latest_trends(drive)
    try:
        import signals
        sig = signals.load(drive)
    except Exception as exc:
        log(f"signals skipped: {str(exc)[:100]}")
        sig = {}
    for page in all_pages(cfg):
        if only and page["key"].upper() not in only_keys:
            continue
        page["_trends"] = trends.get(page["key"].upper(), [])
        page["_signals"] = signals.hint(sig.get(page["key"].upper(), [])) if sig else ""
        try:
            import analytics
            page["_perf"] = analytics.perf_hint(sheet, page["key"]) if not args.preview else ""
            page["_hook_hint"] = analytics.hook_hint(sheet, page["key"]) if not args.preview else ""
        except Exception as exc:
            log(f"[{page['key']}] performance hint skipped: {str(exc)[:100]}")
        try:
            process(page, cfg, ws, rows, now, force=bool(args.force), preview=bool(args.preview))
        except Exception as exc:
            import traceback
            log(f"[{page['key']}] image error: {exc}\n{traceback.format_exc()[-1500:]}")
    if not (args.force or args.preview):
        try:
            cross_share(cfg, ws, rows, now)
        except Exception as exc:
            log(f"cross-share error: {exc}")


# ---------------------------------------------------------------- sister-page cross-shares
def cross_share(cfg, ws, rows, now):
    """Once a week (Sunday, local afternoon) each page shares one recent post of its sister page."""
    import requests
    pairs = cfg.get("cross_share") or {}
    pages = {p["key"]: p for p in all_pages(cfg)}
    for key, partner_key in pairs.items():
        page, partner = pages.get(key), pages.get(partner_key)
        if not page or not partner:
            continue
        local = now.astimezone(ZoneInfo(page["timezone"]))
        if local.weekday() != 6 or local.hour < 12:
            continue
        label = f"share {local.strftime('%G-W%V')}"
        if any(r.get("page") == key and r.get("slot") == label for r in rows):
            continue
        if sum(1 for r in rows if r.get("page") == key and r.get("slot") == label + " (failed)") >= 2:
            continue
        posts = [r for r in rows if r.get("page") == partner_key and str(r.get("fb_post_id", "")).strip()
                 and "failed" not in r.get("slot", "")]
        page_id = os.environ.get(page["page_id_env"], "").strip()
        token = os.environ.get(page["token_env"], "").strip()
        if not posts or not page_id or not token:
            continue
        best = posts[-1]
        lang = (page.get("language") or "").lower()
        footer = clean(partner["image"].get("footer", "")).rstrip(".")
        if "taglish" in lang or "tagalog" in lang:
            msg = f"Mula sa sister page namin na {partner['brand']} - {footer}. I-follow niyo rin sila!"
        else:
            msg = f"From our sister page {partner['brand']}: {footer}. Worth a follow if you like this kind of thing."
        link = f"https://www.facebook.com/{best['fb_post_id']}"
        r = requests.post(f"https://graph.facebook.com/{cfg['graph_api_version']}/{page_id}/feed",
                          data={"message": msg, "link": link, "access_token": token}, timeout=60)
        ok = r.ok
        pid = r.json().get("id", "") if ok else ""
        note = f"shared {partner_key} post {best['fb_post_id']}" if ok else f"share failed {r.status_code} {r.text[:200]}"
        log(f"[{key}] cross-share of {partner_key}: {note}")
        ws.append_row([key, label if ok else label + " (failed)", utcnow().isoformat(timespec="seconds"),
                       "share", f"sister {partner_key}", clean(best.get("headline", "")), pid, note],
                      value_input_option="RAW")
        rows.append({"page": key, "slot": label if ok else label + " (failed)"})


if __name__ == "__main__":
    main()

# Project memory: reels-autoposter

Durable, approved knowledge about this system. Read this first in every new session; add to the
Decision log whenever something is decided. Keep it short and factual.

## What it is
Automated faceless Reels for the owner's Facebook Pages, run by GitHub Actions with a Google Sheet
("Reels Queue") as the queue and log, and Google Drive for renders and published copies
("Reels Autoposter - Published", one .mp4 + .json sidecar per post).

## Pages (config.json)
| Key | Page | Language / audience | Notes |
|---|---|---|---|
| US | Throttle Decoded | US English, cars | 2 AI Reels/day, no bundle clips (originals only); narrator: garage buddy (Algenib) |
| UAE | Stay Decoded | English, hotels/travel | minimal: daily text post only (no Reels) |
| PH | Alaga Explained | Taglish, pets (PH) | light: 5 clip Reels + 1 AI Reel/day; best organic grower |
| PAWS | Pawside Giggles | English, pets | |
| DEM | Navigating Dementia Together | English, caregivers | 3 AI Reels/day; ~60% US viewers; narrator stays gentle |
| FIN | Pera Decoded | Taglish, money (PH/OFW) | daily text post; Reel slot 21:00 PH runs ONLY the scripted series in image.scripted, in order: OFW Money (10 eps, 26 Dec-4 Jan), with a one-off Scam Alert on 1 Jan (OFW Money ep 7-10 move to 2-5 Jan), then OFW Negosyo UAE (5 eps, 6-10 Jan); nothing after they end |
| HOME | Home Hacks Decoded | US English, home tips | 2 AI Reels/day, US time zone |
| HIST | History Decoded | US English, world history | 2 AI Reels/day, case-file look, secret-teller narrator (Fenrir) |
| RET / CRED / MED / SMB | Retirement / Credit / Medical Bills / Small Business Decoded | US English, money basics | YouTube-only (youtube_only: true): Reel + sidecar saved to Published, no Facebook; fact-checked, sourced, general education only |
| BYA | Byahe ni Nanay | Filipino, family travel | owner's own finished videos (byahe.py): 45 Reels + 6 long-forms + Part 2s + Uzbekistan, 2 posts/day 12:00 and 19:00 PH (owner, 2026-11-16) from Drive "Byahe ni Nanay - Queue" (queue.json order); state in sheet tab BYA; LIVE from 2026-11-12 (owner said go); covers from *_THUMB.jpg in the Drive folder; Reels over 90 s trimmed |
| KAS | Chika ng Kasaysayan | Taglish, PH history | kept after the 2-week test (Dec 2026; viral 9-12 Dec, 800+ followers): 1 AI Reel/day 18:30 PH; board fallback when 2+ scenes have no fitting clip (board_min_misses); narrator Tita Chari (Laomedeia, female) |

## How a Reel is made (explainer.py)
1. Gemini writes the script: 3 hook options -> judge picks one; word budget (image.max_words, default 70; lists +25).
2. Fact-check on pages with image.fact_check.
3. Clips: Pixabay/Pexels search + Gemini thumbnail check; Wikimedia Commons public-domain images (image.commons),
   file name must contain the person/place; image.place_guard rejects clips tagged with another place.
   No fitting clip -> post photo still -> reuse another moment of an on-topic clip -> page's generic clip (last resort).
4. Voice: Gemini TTS (page voice + voice_style); Kokoro only where kokoro_voice is set.
5. Captions and scene cuts follow the real speech (faster-whisper word timing, falls back to an estimate).
6. Remotion renders overlays; hook text is visible from frame 0.
7. Gemini video QA watches the result; "block" -> safer photo Reel instead.
8. Hook test (hooktest.py, per page image.hook_test.enabled, OFF until the owner picks pages): 3 openings
   (question, shocking_fact, nobody_tells_you), same clips/scenes 2..n/caption; variant 1 posts in its slot, the
   others post at later slots of the same local time, at least 24 h apart (no new Reel in those slots). analytics.py
   records views (blue_reels_play_count) and 3 s retention (post_video_retention_graph) at 24 h in tab HookTests and
   marks the winner (views x 3 s retention; views x 5 s retention when all keep 99%+ at 3 s, as Facebook's Reels graph reads 100% for the first ~3 s). Sidecars carry hook_test_id/hook_variant; shorts-crossposter sends
   only the winner on. Two-part series are not hook-tested.

## Standing rules
- Free or practical first; paid tools/boosts only with the owner's approval and the exact cost shown.
- No boosting for now (Nov 2026); grow with hooks, retention, more posts, follower invites.
- US content and US audience first (2026-11-04): Gemini spend goes to US pages; PH pages stay minimal.
- Taglish voice-overs: words in config "pronounce" are respelled for the voice only; words in "never_heard" are checked by Whisper and the Reel is not posted if said wrong (e.g. manunulat, never "manunulot").
- Never invent facts, quotes, dates or citations; label legends ("ayon sa kuwento").
- Historical pages: no living politicians or modern party politics.
- Never handle passwords, tokens or keys; the owner adds secrets in GitHub himself.
- Nothing public or irreversible without the owner's go-ahead; previews (images.yml, mode=preview) are safe.
- Owner reads on his phone: short updates, normal hyphens only, full URLs in every instruction.
- Owner's name and email never appear on anything followers see.

## Decision log
- 2026-11-01: About 6 in 10 Reels were falling back to static cards (one scene without a clip killed the Reel). Fixed with scene-level fallbacks; scripts shortened (Reels ran 45-70 s, viewers left at 2-7 s).
- 2026-11-01: Hook rules: hook on the first spoken word, same idea on screen and spoken, open loop + mid re-hook, loop ending, moving scene-1 shot.
- 2026-11-01: Sheets 429 errors -> gspread client retries on 429.
- 2026-11-02: Narrator personas (image.narrator) for KAS, HIST, US. Tita Chari must be a woman: Laomedeia.
- 2026-11-02: Captions synced to real speech with faster-whisper.
- 2026-11-03: Pronunciation guard (transform.speak): respelling + Whisper check, fails closed.
- 2026-11-04: NEW DIRECTION (owner): US content and US audience first; stop spending on low-ROI niches. Pera Decoded paused or minimal; KAS parked (not launched); Alaga Explained light posting only, no extra Gemini spend. Budget goes to History Decoded (2/day, secret-teller style), Navigating Dementia Together (US caregivers; Reels also to its YouTube via shorts-crossposter once the owner adds the token), Home Hacks Decoded and Throttle Decoded (originals only). New US money series for the YouTube channels Retirement Decoded, Credit Decoded, Medical Bills Decoded, Small Business Decoded: original, fact-checked, sourced, no financial-advice framing, no clickbait, own sidecar brand per channel in the Published folder. Per-page numbers and cost change need the owner's approval in chat before anything is switched on.
- 2026-11-04: Approved numbers (owner): AI Reels/day US 2, HIST 2, DEM 3, HOME 2, PH 1 (+5 clip Reels), UAE 0, FIN 0, KAS 0; text posts stay. Spend cap stays US$50/month (option B). HIST case-file + secret-teller style is now the live default. Money series YouTube-only, 1/day each after preview approval (slots stay empty until then).
- 2026-11-05: Money series (RET, CRED, MED, SMB) use the "board" look (animated explainer cards, no stock footage; stock clips failed QA for money topics). Owner approved going live: 1 Reel/day each at 10:00, 13:00, 15:00, 18:00 US Eastern, saved to the Published folder for shorts-crossposter.
- 2026-11-06: Gemini Interactions API began answering 404 "Model not found" for both TTS models (about 16:47 UTC); all Reels failed or fell back to photos. transform._speak_take now skips dead routes and falls back to the classic generateContent API (v1beta) and config tts_extra_models. On that route the style note is NOT sent (it gets read aloud), so narrator tone is plainer until the Interactions route returns.
- 2026-11-09: Byahe ni Nanay Page created (Graph Page ID in secret FB_PAGE_ID_BYA). byahe.py posts the owner's ready-made videos, no AI generation; long-forms via chunked /videos upload. Manual check: Actions > Byahe ni Nanay > check.
- 2026-11-09: Owner approved "board fallback": about 4 in 10 Facebook Reels were going out as still photo cards. Now when no stock clip fits, or the clip version is blocked by video QA, the same checked script is rebuilt in the animated board look (explainer.as_board adds one card per scene with one short Gemini call); photo Reel stays the last resort. Switched on per page with image.board_fallback=true (off until the owner approves the DEM/HIST previews; preview_overrides look=board on DEM and HIST only for those previews). Note tag "board fallback".
- 2026-11-11: Owner approved the DEM/HIST board previews: board_fallback is LIVE on US, DEM, HOME, HIST (preview_overrides removed).
- 2026-11-11: Owner: Byahe ni Nanay goes live 2026-11-12 19:00 PH (byahe.live=true, start_date). Page photos via Actions > Byahe ni Nanay > photos.
- Next: animated text scenes instead of stock footage when nothing fits; one fixed look per page; narrators for the other pages.
- 2026-11-16: Owner: Byahe ni Nanay posts twice a day (12:00 and 19:00 PH, config byahe.post_times). Queue is posted in queue.json file order; the newest queue.json in Drive wins; entries may set "thumb".
- 2026-11-16: Owner: sneak peek ("Abangan") teaser of the next country after each country; queue items can set "hold_days" (rest days after that item before the next post).
- 2026-11-16: Owner: Byahe ni Nanay page photos (cover, profile) must never name the countries visited - each country is a surprise. Cover redone without labels and set via the Page UI (API answers #283 pages_manage_metadata for cover/profile).
- 2026-11-19: Owner: test Chika ng Kasaysayan 1 Reel/day for 2 weeks (keep or park after, by data). Preview showed a reused Korean street clip for Manila, so KAS uses board_fallback + board_min_misses=2 (2+ scenes without a fitting clip -> animated board look). Estimated extra Gemini cost about US$3/month.
- 2026-11-17: Owner: confirm and verify ALL information written in Byahe Reels/captions. Full audit done (two sources each; disagreements removed). Fixed on-screen text in reels 013, 021, 025, 040, 047, 049 (new *_fx files, thumb kept) and the same captions in long-forms 008, 019, 027, 043, 051 via byahe_cut.py patch (frame overlay, *_fx). Posted #6 still shows the disputed '270,000 tonelada' (cannot edit a posted video).
- 2026-11-28: Chika ng Kasaysayan Page created in the owner's Chrome at his request (profile ID 61597239260790; Graph Page ID differs, in secret FB_PAGE_ID_KAS). Owner added FB_PAGE_ID_KAS / FB_TOKEN_KAS; setup check passed. KAS slot 18:30 PH switched on for the 2-week test (review around 2026-12-12).
- 2026-12-24: Owner asked for hook testing (3 openings per Reel, 24 h apart, 24 h views + 3 s retention in the Sheet, winner only to YouTube/Instagram Trial Reel/TikTok, free tools only). Built (hooktest.py; crossposter hooktest.py, Instagram trial_params, TikTok kit/API). Shipped switched off on every page until the owner picks the pilot pages.
- 2026-12-24: Owner left the choice to Claude ("all up to you"). Hook test LIVE on HIST only, 19:00 ET slot only (hook_test.slots): every 3 days that slot runs one test (new Reel A, then B and C at 19:00 the next two days); the 12:00 slot keeps making fresh Reels. Other pages off. TikTok: owner has no TikTok account yet, TT_MODE stays off. KAS 2-week review: kept at 1 Reel/day (no cost change).
- 2026-12-26: Owner asked for a 10-episode "OFW Money" Taglish Reel series (David Bach habits) on the autoposter. Scripts are pre-written in series/ofw_money.json (checked numbers, rates 26 Dec: 1 AED = PHP 17.45, 1 USD = PHP 64.1; owner's 'PHP 642,000' corrected to about PHP 637,000) and posted word for word (images.process_scripted, explainer uses card._script), board look, 1/day 21:00 PH on Pera Decoded from 27 Dec. Fact-check fix/fail = HOLD (episode waits, logged); render/QA error = retry; never a photo-card fallback. After episode 10 the slot posts nothing.
- 2026-12-29: Hook test fix: on 26 Dec the 19:00 ET slot was checked ~30 min before posting, 23.6 h after version A, so B was not due and a second test (fax) started; B/C then posted one day late. Gap tolerance is now 1 h, and no new test starts on a page while another still has queued versions. First result (mammoths): B nobody_tells_you 4,773 views vs A 204 at 24 h.
- 2027-01-01: Owner idea: "Negosyo ideas ng OFW sa UAE - real numbers" series on Pera Decoded, queued after OFW Money (series/ofw_negosyo_uae.json, start 2027-01-05, 21:00 PH). One verified trade figure per product with the source on screen (Tridge / UN Comtrade via WITS), honest start-up steps (foodstuff trading licence, customs importer code, ZAD registration + Arabic label), risks, no income claims. Calamansi and ube have no separate trade code: said so on screen and used the nearest category (lemons/limes; sweet potato). image.scripted now takes a list of series run one after another; each series can carry its own fact_check_context.
- 2027-01-01: Owner asked for a one-off Pera Decoded scam alert on fake "Trump gold" Solana tokens ($UGR United Gold Reserve, 'final warning before January 3' Reels). series/scam_alert_ugr.json (1 episode, tag scam_alert_ugr, caption prefix 'Scam Alert') runs first in image.scripted on 1 Jan 21:00 PH; OFW Money resumes 2 Jan (ep 7-10 on 2-5 Jan), OFW Negosyo UAE follows from 6 Jan. Facts: CoinCodex (no Trump/US link, several same-name tokens), Bitrue (no official website or gold proof found), Cointelegraph (Trump Digital GOLD down ~99% within hours, Aug 2026). No scammer faces or screenshots (board look). Series JSON may set tag and caption_prefix.
- 2027-01-01: Owner OK'd softening the Scam Alert post: the live Facebook caption was edited in Chrome to 'Crypto Alert' with #CryptoAlert/#CryptoSafety (sources prove no Trump link and no gold proof, not that UGR is a scam). Future warnings: label them Crypto Alert / Ingat, not 'scam', unless a source calls it one.
- 2027-01-02: Monetization check (Chrome): no Page is monetized. HIST and HOME already "on the waitlist" for Content Monetization; all others show the 6 waitlist criteria (10,000 followers + 150,000 views/28 days unmet; Alaga 975 followers / 212,087 views is closest, KAS 966 / 91,833). The interest form is only in the Facebook mobile app (web shows criteria only). Stars needs 500 followers for 30 days: KAS 22/30 days, Alaga 17/30. Owner's personal profile is already in Professional mode (344 followers). No Earnings Rate data exists until a Page earns.
- 2027-01-02: Owner asked for a 2-week text + photo post test on HIST, DEM, HOME (community.test, 3-16 Jan, page local dates): the daily community text post becomes fact/teaser/opinion (fact-checked, never a guess photo, no invented first-person anecdotes) and a second daily post at photo_slots (HIST 09:30, DEM 11:30, HOME 16:00 ET) is a real photo (Commons public domain on HIST, else Pexels/Pixabay checked by Gemini) + true fact + one open question, fact-checked, credit line. No video cost. analytics.py writes tab TextPhotoTest (Reels vs text vs photo per page, same dates; comments exclude the Page's own replies; earnings "not monetized"). Before the test, 2.5 months of daily text posts on these pages reached 0-6 people each. Preview: Actions > Community post preview (publishes nothing).

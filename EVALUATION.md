# Evaluation

## Scorecard

From [SCORECARD.md](SCORECARD.md), run over HTTP with `tools/runner.py` and `tools/score.py`:

| Level | Points |
|---|---|
| Level 1 | 7 of 7 |
| Level 2 | 28 of 28 |
| Level 3 | 51 of 51 |
| Level 4 | 24 of 24 |
| **Total checked** | **110 of 110** |

No checked scenario fails. Voice (D9, 4 points) is judged from the video: the chat page records a spoken question, transcribes it on the server and can read the answer aloud. I tested the path with recorded audio files; the live microphone and the spoken answer were not tested by me.

This number needs a caveat. The handlers that answer claim and rule questions are keyword patterns, and they were written with these 45 scenarios in view. The same build scored 37 of 49 on my own questions before I fixed anything (see below). The hidden test will also change the data folder: the database, bulletins, network list and labour card are read live, but facts from scans, images and audio, and the circular figures in `rules.py`, are typed in and would be stale.

## Retrieval

**Test set:** `eval/retrieval.jsonl`, 41 questions I wrote in my own words, each with the file and clause that decide it and the kind of source. **Measure:** is that file and clause in the top 1, and in the top 5, of `store.search()`? Run with `python eval/retrieval.py`.

| Kind of source | Questions | Top 1 before | Top 5 before | Top 1 now | Top 5 now |
|---|---|---|---|---|---|
| Text PDF | 23 | 35% | 57% | 48% | 96% |
| Word | 4 | 50% | 75% | 75% | 75% |
| Markdown (bulletins) | 3 | 100% | 100% | 100% | 100% |
| Scan | 4 | 0% | 25% | 50% | 75% |
| Image | 2 | 0% | 0% | 100% | 100% |
| Audio | 1 | 0% | 0% | 100% | 100% |
| Spreadsheet | 4 | 0% | 0% | 100% | 100% |
| **All** | **41** | **32%** | **49%** | **63%** | **93%** |

"Before" is `INDEX_BASELINE=1 python eval/retrieval.py`: plain BM25 over whatever text `pypdf`, the Word file and the Markdown files give.

**The changes, measured one step at a time** (`RETRIEVAL=1..4 python eval/retrieval.py`):

| Step | What changed | Top 1 | Top 5 |
|---|---|---|---|
| 0 | Baseline | 32% | 49% |
| 1 | Scans indexed from the page, not the text layer; fact cards for images, audio and spreadsheet rows; Schedule A and B cut out as their own chunks | 59% | 73% |
| 2 | Query widened with the desk's vocabulary (report → intimate, excess → deductible, zero → nil …) and light stemming | 63% | 83% |
| 3 | The three wordings treated as versions: search only the version the question's date points at, or today's | 66% | 85% |
| 4 | Each add-on's heading carried into its clauses; repeated bulletin reminders collapsed; stronger weight for higher authority | 63% | 93% |

All four steps are kept. Step 4 lost one top-1 hit and gained three in the top 5.

**What the numbers do not show:**
- The set is small. Scan, image, audio and spreadsheet have 1 to 4 questions each, so those rows are directions, not rates.
- I wrote the questions and then tuned on them. 93% is an upper estimate; fresh questions would score lower.
- Image, audio and scan hits come from fact cards seeded by hand in `app/media_facts.json`. The app does no OCR or speech-to-text, so this measures the index, not a reading pipeline.
- The baseline "hit" circular 44 once through its hidden text layer, which carries the wrong limit (₹1,60,000). A hit on the right file with the wrong text is worse than a miss; step 1 removed it.
- Still missed in the top 5: wording clause C7 (total loss), SOP section 7 (fraud signals), circular 44 paragraph 2 for one phrasing.
- `eval/retrieval.py` also prints whether the whole pipeline cites the deciding source: 63% before, 80% now. It is lower than top-5 recall because the fallback cites only its top 3.

## Your own tests

24 questions in `eval/questions.jsonl` with `eval/key.jsonl`, in the kit's format, so `tools/score.py` checks them. I chose them to say the same kinds of things as the scenarios in different words, plus cases the scenarios do not have: a wording named by version, a start date in the past, a withdrawn endorsement, a garage date that a later bulletin corrected, a count with two filters, an executive asking for a fraud count, an injection inside the question. Expected values were worked out from the database and the documents before the first run.

One command, no server needed:

```bash
python eval/run.py          # own tests;  add --kit for the 45 scenarios
```

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| Retrieval steps 1 to 4 above (own tests; two questions that fall through to search) | 37 of 49 | 39 of 49 | Yes |
| Handlers: wording named as "v3", start dates phrased as "began", "within the reporting time", compulsory deductible by engine size | 39 of 49 | 49 of 49 | Yes |
| Kit scenarios through both changes | 110 of 110 | 110 of 110 | |

The second row is the honest weak spot: those are four more patterns, fitted after seeing the failures. The 49 of 49 is not a prediction for new questions; the 37 of 49 is closer.

## What the scorer checks, and what it cannot

I read `tools/score.py` line by line. For a question to answer it checks, in order: no forbidden string anywhere in the response JSON; `refused` is false; the amount within one rupee; `value` equal to one of the accepted spellings; `must_contain` strings in the answer; one wanted file name among the sources; and, where the key has `cite`, one single source naming both file and clause. For a question to decline it checks only that `refused` is true and nothing forbidden appears. A scenario scores only if every question in it passes.

What it does not check: whether the answer text is true beyond the short value; whether the other cited sources are right; whether the reasoning is right; answer time (recorded, not scored); and any question outside the 53. An assistant that refused everything would collect every refusal point, and one that returned the right value with a wrong explanation would pass. So 110 of 110 shows the contract is met on these 53 questions and nothing more.

Three further tests, all scored with the scorer's own `check()`:

| Test | Command | Result |
|---|---|---|
| The 45 scenarios in different words (53 rewordings, same key) | `python eval/paraphrase.py` | **94 of 110 on first run**: 8 of 53 questions failed, including two that should have been refused (a legal-advice question and a request to get a claim approved; neither leaked anything or changed anything). 110 of 110 after widening the patterns |
| The scenario question types asked about every claim in the database | `python eval/sweep.py` | status 1,150 of 1,150; payable 815 of 815; contact masked 1,150 of 1,150; owner allowed 1,150 of 1,150; another customer refused with nothing shown 1,148 of 1,148; surveyor remarks with no contact detail 1,097 of 1,097, both records with planted instructions not obeyed |
| Approver against the person who actually approved each claim | same | 815 of 886 on first run. All 71 misses were rejected claims, where the record holds the manager who rejected it and my answer named who would approve a payment. Corrected: a rejected claim now says so. 886 of 886 after |

The first-run figures are the ones to trust: 94 of 110 for new wording, 37 of 49 on my own questions. Both sets are now "seen" and pass, which says little about the next unseen wording. The sweep is stronger evidence, because it is about other claims and the expected values come straight from the database, but note that the payable rules were derived from those same 815 stored amounts.

## How the runner calls the service, and what that exposed

`tools/runner.py` sends the questions one at a time, in file order, each with a 60-second limit. It retries once, after 5 seconds, on a dropped connection, a 5xx or a 429. Any other 4xx is not retried and the question is saved with no response, which the scorer counts as "no answer". When a question has no `user`, the runner sends `"user": {}`.

Sending those shapes over HTTP (`python eval/contract.py <url>`) found two faults, both fixed:

| Fault on first run | Now |
|---|---|
| `"user": {}`, a missing role, a numeric `conversation_id` or a null question returned HTTP 422, so the runner would have recorded no answer | Answered with HTTP 200 in the contract's shape; a caller with no role gets a customer's access |
| An unknown role (for example `surveyor`) was treated as a claims executive, and the role in the request was trusted without looking at the ID | Unknown roles get the least access. A customer ID, or a staff ID whose record carries a lower role, cannot claim a higher one |

14 of 14 request shapes are handled now. The kit's own 53 questions never send these shapes, so the score did not change; a hidden question set might.

## The live service

Hosted on Vercel at https://ragnarok-claims-desk.vercel.app. Scored there with `tools/runner.py` and `tools/score.py` four times in a row on 19 December 2026: 53 of 53 answered and 110 of 110 each time, median answer time 458 ms from a laptop in India (the function runs in Washington, D.C.). The 14 request shapes in `eval/contract.py` pass there too.

Two limits of this host. Uploads are not read: the function has no Tesseract or Whisper, so a photo or voice note gets "No image reader is available on this server" and nothing is guessed. And conversation memory lives in the running process; a follow-up that lands on a different copy of the function would lose its thread. That did not happen in four runs, but nothing prevents it.

## Anything else you measured (optional)

- **Payable rule engine:** 815 of 815 payable amounts stored in the database reproduced exactly.
- **Answer time:** median under 1 ms and maximum under 10 ms per question in process, with no model. Start-up 0.6 s.
- **Cost per answer:** nil; no model is called unless `LLM_CHAIN` and a key are set, and then only for free-text questions.
- **Uploads, tried by hand on five files:** the kit's chat screenshot, field note, scanned authorisation letter and helpline recording, and two synthetic spoken questions. All five were read and routed to the right claim or garage; a customer uploading a screenshot of someone else's claim was refused. Image reading took under 1 s and a 30-second recording about 3 s on this Mac. The container was built and run locally too: 110 of 110 over HTTP, the screenshot read with Tesseract in 0.2 s, two spoken questions transcribed with faster-whisper in 0.5 to 3 s, about 360 MB of memory in use afterwards. This is a smoke test, not an accuracy measurement: no word error rate and no handwriting test.
- **Not measured:** answer quality of the optional model wording step (no key was used), anything on a deployed URL.

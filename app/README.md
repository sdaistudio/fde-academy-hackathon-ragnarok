# LaneSure claims desk assistant

A working `POST /ask` service for the RAGnarök hackathon kit, with a chat page for trying it.

    pip install -r app/requirements.txt
    python app/app.py            # then open http://127.0.0.1:8000

Score it with the kit's own tools:

    python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
    python tools/score.py --key scenarios/key.jsonl --answers answers.jsonl --scorecard SCORECARD.md

## How it answers

Route first, retrieve second; a model only words free-text answers.

| File | What it does |
|---|---|
| `app/app.py` | `POST /ask`, `GET /` (chat page), `GET /api/meta` |
| `app/desk.py` | Gate (who may ask what), understanding (IDs, dates, intent), the claim and rule handlers, the fallback search |
| `app/rules.py` | Payable amount, approval limit, reporting deadline, photo limit, towing limit. Reproduces all 815 stored payables |
| `app/store.py` | Read-only database, clause chunks with a small BM25, garage timeline parsed from the bulletins, labour card formulas |
| `app/media_facts.json` | Facts that exist only in a scan, image or recording, seeded from a one-off reading |
| `app/media.py` | Reads an uploaded photo, scan, PDF or voice note into text with free local tools; `POST /ask-media` in `app.py` uses it |
| `app/ocr_vision.swift` | Mac-only image reader, compiled on first use into `app/.cache/` |
| `app/llm.py` | Optional. Words a free-text answer from retrieved clauses when `LLM_CHAIN` and a free key are set |
| `app/static/chat.html` | The chat page: pick a persona and ID, see the answer, value, sources and the steps taken |

No key is needed: every scenario answer is produced by code and templates. Without a model, a free-text question that no rule covers gets the closest clause quoted.

## Known limits

- Own tests and retrieval measurements are in `eval/`; see `EVALUATION.md`.
- The rule handlers match questions by keyword patterns. They were written with the kit's 45 scenarios in view, so the score on those says little about unseen phrasing.
- `media_facts.json` and the circular figures in `rules.py` are seeded by hand. If the hidden test changes a scan, an image or a circular, those answers will be stale. The database, bulletins, garage list and labour card are read live from `DATA_DIR`.
- Uploads: the image reader and speech engine depend on the machine (Tesseract or Apple Vision; mlx-whisper, faster-whisper or Groq). The container's engines (Tesseract, faster-whisper) were run locally in Docker. An upload only supplies an ID or the spoken question; facts inside a photo (an odometer reading, say) are not extracted.
- Conversation memory is in process and lost on restart.

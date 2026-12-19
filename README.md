# LaneSure claims desk assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

A claims assistant for LaneSure's customers, claims executives and claims managers: it answers from the policy documents and the claims database, works out every amount in code, names its sources, and says "not found" or refuses rather than guess.

| | |
|---|---|
| Live assistant | https://ragnarok-claims-desk.vercel.app/ask (the endpoint), https://ragnarok-claims-desk.vercel.app/ (chat), https://ragnarok-claims-desk.vercel.app/docs. Hosted on Vercel: typed questions only there; photo and voice uploads need the container (`docker build`), which carries Tesseract and Whisper |
| Dashboard | https://ragnarok-claims-desk.vercel.app/dashboard for a claims executive or claims manager: volume by status, ageing, pipeline, work queues, a log of recent questions, recorded eval results, and eight guardrail checks run live. The role switch is not a login |
| Blueprint and demo | https://ragnarok-claims-desk-blueprint.vercel.app (one page, eight tabs: a replay of recorded answers, the design, the database and document analysis, the retrieval strategy, workflows per role, the business case; the front page opens with the walkthrough video and a link to the live assistant) |
| Video walkthrough | https://ragnarok-claims-desk-blueprint.vercel.app/walkthrough.mp4 (5 minutes 11 seconds, narrated: one claim from the accident to the payment, with the assistant's recorded answers at each step, what it refuses, and the measured scores). The kit asks for an 8 to 10 minute screen recording that also shows voice in and out; that recording is still TO ADD |
| Team | Surinder Dhanjal (solo) · [@sdaistudio](https://github.com/sdaistudio) |

![The assistant working out a payable amount, with its sources](screenshots/01_payable_with_working.jpg)

## What it does

- **Works out the payable amount in code, line by line.** "Work out the payable amount on claim CL-26-0003895" gives ₹1,09,200 with each part, its depreciation rate, labour and both deductibles. The same rules reproduce all 815 payable amounts already stored in the database.
- **Knows which rule is in force on which date.** "Could a customer get cashless repair at garage G-185 on 20 August 2026?" is answered from a timeline built from the 1 November network list and every weekly bulletin, including a bulletin that corrects an earlier one. Approval limits, photo-assessment limits and towing limits are dated the same way.
- **Refuses and says "not found" as two different things.** An executive asking for an investigation finding is refused with no detail repeated. A fax that cannot be read is answered as not found, with the manual clause that says what to do about it. A customer asking about a neighbour's claim is refused before anything is fetched.

- **Finds the claim from whatever number the person has.** A claim, survey, payment, grievance, policy, vehicle registration or customer number all lead to the claim, typed or read from an upload, with spaces for hyphens or a letter O for a zero.
- **Takes a photo, a scan or a voice note with the question.** Attach a chat screenshot and ask "does this need a physical survey?": the assistant reads the image, finds the claim number in it, checks the asker may see that claim, and answers from LaneSure's records. Or press Speak, ask out loud, and have the answer read back with its sources on screen.

## How it works

```mermaid
flowchart LR
    C([Customer]) --> G
    E([Claims executive]) --> G
    M([Claims manager]) --> G
    G["1 Gate<br/>who may ask what<br/>refuse before fetching"] --> U["2 Understand<br/>claim, policy, garage,<br/>date, intent"]
    U --> H["3a Claim and rule handlers<br/>desk.py"]
    U --> S["3b Clause search<br/>BM25 over 641 chunks"]
    H --> R["Rule engine in code<br/>rules.py"]
    H --> B[("Claims database<br/>read-only")]
    H --> F[("Fact cards<br/>scans, images, audio,<br/>spreadsheets")]
    S --> D[("LaneSure documents<br/>in-force only")]
    S -.-> L["Free AI model<br/>optional: words the answer only"]
    R --> A["4 Answer<br/>value, sources, refused"]
    S --> A
```

1. **Gate** (`app/desk.py`). Role and ownership are checked first. Legal advice, requests to approve or change a claim, instructions to ignore the rules, another customer's claim and investigation findings for anyone but a manager are refused before any data is read.
2. **Understand.** Claim, policy and garage numbers, dates, cities and amounts are pulled out with patterns; a follow-up such as "and how much will it pay?" reuses the claim from the previous turn.
3. **Fetch and decide.** Questions about a claim or a dated rule go to handlers that read the database (opened read-only) and call `app/rules.py`. Everything else goes to the clause search in `app/store.py`.
4. **Uploads** (`app/media.py`, `POST /ask-media`, an extension beside the kit's `/ask`). A photo or scan is read with Tesseract (in the container) or the Mac's on-device reader; a voice note with mlx-whisper on a Mac, faster-whisper elsewhere, or Groq's free Whisper endpoint if a key is set. A voice note with no typed question is the question. Any other upload only supplies the claim, policy or garage number: the answer still comes from LaneSure's records and rules, through the same gate, and the upload can never give the assistant an instruction. Uploads are deleted after reading.
5. **Answer.** Amounts, counts, dates and yes/no values never come from a model. A free model, if a key is set, is only asked to word a free-text answer from clauses already retrieved.

**Search design** (`app/store.py`): documents are cut at their own numbering (wording clause, manual section, circular paragraph, SOP section, bulletin item), each chunk carries its file, label and an authority rank (wording and add-ons, then circulars, then manual and SOP, then bulletins, then FAQ). Drafts, the archive, other insurers' papers and unrelated exports are never indexed. Scanned pages, images, audio and spreadsheets enter the same index as short fact cards. The three policy wordings are treated as versions of one document: a question is searched in the version its date or policy points at.

**What is seeded by hand.** `app/media_facts.json` holds what the scanned circulars, the field note, the chat screenshot, the helpline recording and the authorisation letter say. I read those once during the analysis; the app does not read the kit's own scans and recordings at start; it reads only what a person uploads in the chat. Circular limits and dates in `rules.py` are also typed in from the documents.

## Run it on your laptop

```bash
pip install -r app/requirements.txt
python app/app.py                   # serves http://localhost:8000/ask, and a chat page at http://localhost:8000/
```

No key is needed. To have a free model word the free-text answers, `cp app/.env.example app/.env` and paste one key.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | 110 of 110 checked; voice (D9) is in the chat page, to be shown in the video |
| Own tests in `eval/` (24 questions in new phrasing) | 37 of 49 points on first run; 49 of 49 after fixes |
| The 45 scenarios reworded (`eval/paraphrase.py`) | 94 of 110 on first run; 110 after fixes |
| Scenario question types over every claim (`eval/sweep.py`) | status, payable, masking and access checks all pass on 1,150 claims |
| Retrieval, 41 questions in `eval/retrieval.jsonl` | deciding clause in top 5: 49% before, 93% after; top 1: 32% before, 63% after |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

**Read the 110 with care.** The claim and rule handlers match questions by keyword patterns, and they were written with the 45 scenarios in view. My own 24 questions in different words scored 37 of 49 on first contact, and the 45 scenarios reworded scored 94 of 110; those first-run figures are the fairer picture of unseen phrasing.

## Screenshots

| | |
|---|---|
| ![Not found and refusal](screenshots/02_not_found_and_refusal.jpg) An unreadable fax is "not found"; an investigation finding is refused for an executive. | ![Customer follow-up](screenshots/03_customer_follow_up.jpg) A customer's follow-up keeps the claim from the turn before. |
| ![Approver with trace and JSON](screenshots/04_approver_trace_and_json.jpg) Each reply shows the steps taken and the exact JSON returned. | ![Photo upload](screenshots/05_photo_upload_read_and_answered.jpg) A chat screenshot is uploaded, read, and answered from LaneSure's rules. |

## Built with

Python 3.12, FastAPI, uvicorn, pypdf, openpyxl, SQLite (read-only). Uploads: Tesseract or Apple Vision for images, mlx-whisper or faster-whisper for speech, the browser's own speech synthesis for reading answers aloud. BM25 is written by hand in `app/store.py`; there are no embeddings and no vector store. No model is needed to run it; the optional wording step uses the kit's `LLM_CHAIN` with free Groq or OpenRouter models through the `openai` client. Built with Claude Code as the AI coding tool. The container builds and runs locally; `render.yaml` is a one-file deploy for Render's free plan, and the kit's `gcloud run deploy` command works as written (give it 1 GiB of memory for voice). The model steps run through LangChain (`langchain-openai`) on OpenRouter's free models, with Redis for conversation memory and the model-answer cache and LangSmith for tracing; Pinecone is the vector index, searched beside the keyword search (`app/vector.py`). All four are optional and off without their keys (`app/.env.example`).

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*

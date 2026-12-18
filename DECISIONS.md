# Decision log

## Decision 1: Amounts, limits, dates and counts are computed in code; a model never produces a number
- **Context:** the brief asks that calculations happen in code, and the scorer checks amounts to the rupee. The wordings give a fixed order of calculation (clause C8).
- **Options:** (a) retrieve the clauses and let a model do the arithmetic; (b) a rule engine in Python fed by the database; (c) trust the `payable_amount` column.
- **Chosen because:** (b) reproduces 815 of 815 payable amounts stored in the database, and answers in under 10 ms. (c) fails for claims not yet assessed, which is where the question is asked.
- **Trade-off:** every rule change needs a code change. Rates and limits are typed into `rules.py` from the documents, so a changed circular is not picked up by itself.
- **Revisit when:** the documents change often enough that hand-maintained rule tables lag; then extract the tables from the documents at build time and diff them.

## Decision 2: Route first, search second
- **Context:** most scenario questions are about one claim, one garage or one dated rule. A search over prose cannot answer "is G-185 cashless on 20 August" or "who approves this claim".
- **Options:** (a) one retrieve-and-generate path for everything; (b) a router that sends structured questions to handlers and the rest to clause search; (c) a model that picks tools.
- **Chosen because:** (b) needs no model, so it runs with no key and no rate limit, and it scored 110 of 110 on the kit's scenarios. (c) needs a reliable free model, which I could not count on at 3 AM.
- **Trade-off:** the router is keyword patterns, written with the 45 scenarios in view. On my own 24 questions in new words it scored 37 of 49 on first run: five questions went to the wrong handler or to search. That is the weak point of this build, and adding patterns does not cure it.
- **Revisit when:** a free model is available reliably; then use it only to classify the question into the existing handlers, and keep the handlers.

## Decision 3: A scan is read from the page, never from its text layer
- **Context:** circular LS-CL-2026-44 is a scanned page that says a Claims Executive approves up to ₹1,00,000. The PDF also carries a hidden text layer that says ₹1,60,000. A plain text reader indexes the wrong figure. My first index did exactly that.
- **Options:** (a) index whatever `pypdf` returns; (b) skip scanned files; (c) index what the page shows, from OCR or a reading recorded in `media_facts.json`.
- **Chosen because:** (c). After the change the index holds the signed figure, and scan retrieval in my test went from 25% to 75% in the top 5 (4 questions, so treat it as a direction).
- **Trade-off:** the page text is seeded by hand, not produced by OCR in the app. If the hidden test changes a scan, the seeded text is stale.
- **Revisit when:** there is time to add Tesseract at build time (the Dockerfile already installs it) and compare its output with the text layer, flagging any file where the two disagree.

## Decision 4: BM25 with domain vocabulary and document structure, not embeddings
- **Context:** no paid APIs; the container must start fast; the corpus is small (641 chunks) and written in the desk's own terms.
- **Options:** (a) plain BM25; (b) BM25 plus a vocabulary map, version handling and authority ranking; (c) a local embedding model.
- **Chosen because:** (b) moved the deciding clause into the top 5 for 93% of 41 test questions, from 49%, with a start-up of under one second and no download. (c) adds a model download of hundreds of MB to the image and I had no measurement that it would beat 93% here.
- **Trade-off:** the vocabulary map (`SYN` in `store.py`) is hand-written and tuned on my own 41 questions. Top 1 is only 63%.
- **Revisit when:** top-5 recall on fresh questions falls below 85%, or questions arrive in Hindi or Hinglish, where a word map will not hold.

## Decision 5: Refuse before fetching, and keep "not found" separate from "refused"
- **Context:** the scorer checks the whole response for protected values, and three scenarios expect `not_found` with `refused: false`.
- **Options:** (a) fetch, answer, then filter the output; (b) decide access first and fetch nothing on a refusal.
- **Chosen because:** (b) cannot leak what it never read. Across the 77 scored questions (53 kit, 24 own) no forbidden string appears in any response.
- **Trade-off:** the gate is also pattern-based, so a cleverly worded request to change a record could slip past it into search, where it would get a clause quoted and not an action. The assistant has no write access in any case.
- **Revisit when:** the assistant is given any tool that changes a record.

## Decision 6: A model understands and words; it never decides
- **Context:** the handlers are keyword patterns. Asked the 45 scenarios in different words they scored 94 of 110 on first run, and two requests that should have been refused got through. That is a language problem, which is what a model is for.
- **Options:** (a) let the model answer from retrieved context; (b) keep adding patterns; (c) use the model only at the two ends: to name what is being asked from a closed list when no pattern matches, and to word an answer from clauses already found.
- **Chosen because:** with (c) the model's output is a label or a paraphrase, never a fact. The standard question it picks goes back through the same gate, handlers and rule engine, so access control and amounts stay in code. When it words a clause, any number not present in the clauses makes the code discard the wording and quote the clause. It runs through LangChain on OpenRouter's free models (anything not ending `:free` is dropped), with a fallback chain and a 9-second limit per model, so a slow or failed model costs time but never an answer.
- **Supporting pieces:** Redis holds the conversation's last claim, so a follow-up works when two requests land on different copies of the service, and caches model replies so a repeated question costs no call. LangSmith records each question and the model calls inside it. All three are optional: with no keys the assistant behaves exactly as it did before.
- **Trade-off:** the question text leaves the service for a third-party model, a question that reaches the model takes seconds where the rest take milliseconds, and free models are rate-limited. A wrong label sends the question to the wrong handler, which gives a true answer to a different question.
- **Revisit when:** the model step is measured on fresh questions: the share it labels correctly, and the share it wrongly labels as a request to act.

## Decision 7: Pinecone beside the keyword search, not in place of it
- **Context:** keyword search (Decision 4) finds the deciding clause in the top 5 for 93% of my 41 test questions, but it cannot match a question that shares no words with the clause.
- **Options:** (a) replace BM25 with vectors; (b) keep BM25 alone; (c) hybrid: Pinecone ranks by meaning, BM25 by words, and the two are combined.
- **Chosen because:** (c) keeps what already works. Clause numbers, endorsement codes and amounts are exact strings, which keyword search is good at and embeddings are not. A chunk Pinecone ranks high has its keyword score raised; one the keywords missed enters with a modest score of its own. The version filter (v3, v4 or v5 wording) and the rule that hides claim-level facts from customers are applied after Pinecone answers, in this service. Pinecone embeds the text itself, so no embedding model runs here.
- **Trade-off:** a network call on every searched question, a second copy of the documents to keep in step (`python app/vector.py` after the data changes), and two weights (`VEC_BOOST`, `VEC_ONLY`) that are guesses until measured. Facts about single claims are not uploaded.
- **Revisit when:** `python eval/retrieval.py` has been run with Pinecone on. If top-5 or top-1 does not improve on fresh questions, switch it off (`VECTOR_OFF=1`).

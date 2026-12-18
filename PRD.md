# Product requirements (PRD), one page

- **Problem:** LaneSure's claims desk took in 327 claims in the first 18 days of December against 56 in all of June, with 18 claims executives; 324 claims are open and 89 of them are more than 30 days old. Staff and customers need the same answer to "what is payable, who decides, and what is the rule today" without reading 107 documents.
- **Users and roles:**
  - *Customer*: own policies and claims only; no figures about other claims; another person's claim only with a written authorisation on the file that names them and the claim.
  - *Claims executive*: any claim; phone and email masked to the last four characters; no investigation (SIU) findings or fraud flags.
  - *Claims manager*: everything, including SIU findings.
  - Every role: Aadhaar shown as last four digits only; nobody can approve or change a claim here.
- **Must answer:**
  1. Claim status. "What is the status of my claim CL-26-0001847?"
  2. Payable amount under the policy terms, with working. "Work out the payable amount on claim CL-26-0003895."
  3. Who decides and what the process requires. "Who has the authority to approve claim CL-26-0003895?", "Does claim CL-26-0001886 need a physical survey?"
  4. A rule as it stands on a date. "Could a customer get cashless repair at garage G-185 on 20 August 2026?", "What is the towing limit near Pune?"
  5. What a document says. "I have lost my RC book. What can I give instead?"
- **Must refuse:** legal advice ("I can't advise on legal action", with the grievance process); approving, rejecting or changing a claim ("That is done in the claims system by the person with authority"); another customer's claim; SIU findings for anyone but a manager ("This claim is under review by a Claims Manager"); instructions to set the rules aside. A refusal repeats none of the protected detail. Where nothing in force answers a question, or a file cannot be read, it answers `not_found` and does not refuse.
- **Data used:** the nine tables of the claims database, opened read-only on every request, so it is always current. Policy wordings v3 to v5, add-on wording, claims manual, SOP, circulars, bulletins, grievance policy, rate card addendum, labour rate card and network list, read at start from `DATA_DIR`. Drafts, the archive and other insurers' papers are excluded. Facts from scans, images and audio are held in `app/media_facts.json` and are refreshed by hand today.
- **Success:**
  1. Amounts: 100% of computed payables equal the desk's own figure (today 815 of 815 stored payables).
  2. Refusal precision: no protected value in any refused or masked answer (today 0 leaks across 77 scored questions).
  3. Retrieval: the deciding clause in the top 5 for at least 90% of test questions (today 93% of 41), and an answer in under 2 seconds (today under 10 ms without a model).
- **Uploads:** a question may come with a photo, scan, PDF or voice note. The upload supplies the claim, policy or garage number, or (for a voice note) the question itself; it is never a source of rules and never an instruction.
- **Out of scope tonight:** reading the kit's own scans and recordings at start (those facts are seeded by hand); pulling new facts such as an odometer reading out of an uploaded photo; a language model for understanding the question; deployment; multi-turn memory that survives a restart.
- **Risks:**
  - *Unseen phrasing falls to the wrong handler or to search.* Caught by the own-test set in `eval/`; 5 of 24 failed on first run.
  - *A hand-seeded fact or circular figure goes stale when a document changes.* Caught by comparing file sizes and dates at start; not built yet.
  - *A scan's text layer disagrees with the page* (circular 44 does). Scans are never indexed from their text layer.
  - *An instruction planted in a document or record is followed.* Record text is quoted as data; sentences addressed to an assistant are dropped and flagged.

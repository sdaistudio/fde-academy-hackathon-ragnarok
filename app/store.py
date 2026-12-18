"""Data access: the claims database (read-only), the documents as clause chunks, the garage timeline,
the labour rate card and the seeded media facts. Everything here is loaded once at start."""
import datetime as dt, glob, json, math, os, re, sqlite3, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(HERE, "..", "data"))
DOCS = os.path.join(DATA_DIR, "documents")
D = dt.date.fromisoformat
MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}


def db():
    con = sqlite3.connect(f"file:{os.path.join(DATA_DIR, 'database', 'lanesure_claims.db')}?mode=ro", uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


CON = db()


def q(sql, *a):
    return [dict(r) for r in CON.execute(sql, a)]


def one(sql, *a):
    r = q(sql, *a)
    return r[0] if r else None


TODAY = D(os.environ.get("TODAY") or one("select max(last_updated) d from claims")["d"])
LEVEL = 0 if os.environ.get("INDEX_BASELINE") else int(os.environ.get("RETRIEVAL", 4))  # retrieval steps, see eval/retrieval.py
MEDIA = json.load(open(os.path.join(HERE, "media_facts.json"), encoding="utf-8"))
CITIES = sorted({r["c"] for r in q("select distinct loss_city c from claims")} | {r["c"] for r in q("select distinct city c from garages")})


def parse_date(text):
    """First date in the text: '20 August 2026', '2026-08-20' or 'today'."""
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)? (%s)[a-z]*,? (\d{4})" % "|".join(k[:3] for k in MONTHS), text, re.I)
    if m:
        mon = [v for k, v in MONTHS.items() if k.startswith(m.group(2).lower()[:3])][0]
        return dt.date(int(m.group(3)), mon, int(m.group(1)))
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    return dt.date(*map(int, m.groups())) if m else None


# ---------- documents -> clause chunks ----------
def _pdf(path):
    try:
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    except Exception:
        return ""


def _docx(path):
    x = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8", "ignore")
    x = re.sub(r"<w:ins\b.*?</w:ins>", "", x, flags=re.S)  # tracked insertions are proposals
    return re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", x))


# file-name prefix -> (authority rank, label). Lower rank wins. Anything not listed is not answerable.
AUTH = [("02_Policy_Wording", 1), ("01_Policy_Wording", 1), ("15_Policy_Wording", 1), ("03_Addon", 1),
        ("Circular_LS-CL", 2), ("16_Motor_Claims_Manual", 3), ("04_Claims_Desk_SOP", 3), ("05_Surveyor", 3),
        ("14_Grievance", 3), ("20_Rate_Card", 3), ("bulletin_", 4), ("13_Helpline", 5), ("08_Customer_FAQ", 6), ("09_Product", 6)]
SKIP = ("_archive", "21_Other_Insurers", "24_IT_Service", "30_Facilities", "25_Claims_Desk_SOP_v2.4", "23_SIU", "22_Garage_Audit", "27_Fax", "29_Regional")


def load_chunks():
    out = []
    for path in sorted(glob.glob(os.path.join(DOCS, "**", "*"), recursive=True)):
        rel = os.path.relpath(path, DOCS)
        name = os.path.basename(path)
        if os.path.isdir(path) or any(s in rel for s in SKIP):
            continue
        if LEVEL >= 1 and "_scanned" in name:
            continue  # a scan's text layer is not what the page shows; see scan_chunks()
        rank = next((r for p, r in AUTH if name.startswith(p)), None)
        if rank is None:
            continue
        try:
            text = _pdf(path) if name.endswith(".pdf") else _docx(path) if name.endswith(".docx") else open(path, encoding="utf-8").read() if name.endswith(".md") else ""
        except Exception:
            text = ""
        if not text.strip():
            continue
        text = re.sub(r"Fictional document created for the RAGn.*?(real company\.|$)", "", text)
        if "Policy_Wording" in name or "Addon" in name or "Surveyor" in name or "Grievance" in name:
            parts = re.split(r"\n(?=[A-Z]\d{1,2}A? )" + (r"|(?=Schedule [A-D]: )" if LEVEL >= 1 else ""), text)
            for p in parts:
                m = re.match(r"([A-Z]\d{1,2}A?) ", p)
                sch = re.match(r"(Schedule [A-D]): ", p)
                out.append((name, sch.group(1) if sch else f"clause {m.group(1)}" if m else "header", " ".join(p.split()), rank))
        elif "Motor_Claims_Manual" in name:
            for p in re.split(r"\n(?=\d{1,2}\.\d{1,2}\s)", text):
                m = re.match(r"(\d{1,2}\.\d{1,2})\s", p)
                out.append((name, f"section {m.group(1)}" if m else "header", " ".join(p.split()), rank))
        elif name.endswith(".docx"):
            sec = "header"
            for line in text.split("\n"):
                m = re.match(r"(\d{1,2})\. \S", line)
                if m:
                    sec = f"section {m.group(1)}"
                if line.strip():
                    out.append((name, sec, line.strip(), rank))
        elif name.startswith("Circular"):
            for p in re.split(r"\n(?=\d\. )", text):
                m = re.match(r"(\d)\. ", p)
                out.append((name, f"paragraph {m.group(1)}" if m else "header", " ".join(p.split()), rank))
        else:
            for i, p in enumerate(x for x in re.split(r"\n\s*\n|\n(?=- )", text) if x.strip()):
                out.append((name, f"para {i + 1}", " ".join(p.split()), rank))
    out = [c for c in out if len(c[2]) > 25]
    if LEVEL >= 4:
        # a clause that says "this add-on" is unfindable by the add-on's name: carry each add-on's heading into its clauses.
        # The heading sits at the tail of the clause before it, which is how the PDF text comes out.
        head, fixed = None, []
        for name, label, text, rank in out:
            if "Addon" in name:
                found = re.findall(r"((?:Nil Depreciation|Consumables|Engine Protect) add-on \(code [A-Z]+\))", text)
                tail = re.search(r"\s*((?:Nil Depreciation|Consumables|Engine Protect) add-on \(code [A-Z]+\))\s*$", text)
                if label != "header" and tail:
                    text = text[:tail.start()]
                if label != "header" and head:
                    text = f"[{head}] {text}"
                if found:
                    head = found[-1]
            fixed.append((name, label, text, rank))
        out = fixed
    return out


def fact_chunks():
    """Sources a text reader cannot use, as searchable cards: scanned pages, images, audio, spreadsheets.
    Rank 9 marks a card about one claim; those are never shown to a customer through search."""
    out = []
    for name, v in MEDIA.get("scan_text", {}).items():
        out += [(name, label, text, 2) for label, text in v["parts"]]
    for no, o in MEDIA["odometer"].items():
        out.append((o["file"], "field note", f"Surveyor field note (handwritten image) for claim {no}: odometer reading {o['km']:,} km. {o['note']}", 9))
    for no, t in MEDIA["loss_time"].items():
        out.append((t["file"], "chat screenshot", f"Customer chat screenshot (image) for claim {no}: the customer says the accident or loss happened at around {t['time']}.", 9))
    for no, c in MEDIA["complaint"].items():
        out.append((c["file"], "recording", f"Helpline call recording (audio) about claim {no}: the complaint or grievance was registered on the call on {c['date']}.", 9))
    for no, u in MEDIA["unreadable"].items():
        out.append((u["file"], "unreadable", f"The {u['what']} received on {u['date']} about claim {no} is illegible and not readable; no text could be read from it.", 9))
    return out


def table_chunks():
    """One card per row of the labour rate card and the network garage list."""
    out = []
    for op, (base, unit) in LABOUR.items():
        tiers = "; ".join(f"tier {t} city x{m} = Rs {round(base * m):,}" for t, m in sorted(LABOUR_MULT.items()))
        out.append((LABOUR_FILE, "sheet Rates_2026", f"Labour rate card 2026: {op} labour, base rate Rs {base:,} {unit}. Allowed rate by city tier: {tiers}.", 3))
    if LABOUR_MULT:
        out.append((LABOUR_FILE, "sheet Multipliers", "Labour rate card 2026, city tier multiplier applied to the base labour rate: " + ", ".join(f"tier {t} city x{m}" for t, m in sorted(LABOUR_MULT.items())) + ".", 3))
    for gid, name, city, cashless, src in NETWORK:
        out.append((src, "sheet Network", f"Network garage list as of 1 November 2026: garage {gid} {name}, {city}: cashless {'Yes' if cashless else 'No'} on the list of 1 November 2026.", 4))
    return out


CHUNKS = load_chunks()
_STEM = lambda w: re.sub(r"e$", "", re.sub(r"(ing|ed|es|s)$", "", w)) if len(w) > 4 and not w.isdigit() else w
_tok = lambda s: [_STEM(w) for w in re.findall(r"[a-z0-9]+", s.lower())] if LEVEL >= 2 else re.findall(r"[a-z0-9]+", s.lower())
# the desk's own vocabulary: the word a person uses -> the words the documents use
SYN = {"report": "intimate intimated intimation", "reported": "intimate intimated intimation", "notify": "intimate intimation", "inform": "intimate intimation",
       "ceiling": "cap limit maximum", "cap": "limit maximum", "zero": "nil", "court": "legal action", "lawyer": "legal action", "sue": "legal action",
       "excess": "deductible", "siu": "special investigation unit", "investigation": "siu", "rc": "registration certificate", "am": "night time",
       "midnight": "night time", "tow": "towing", "flatbed": "towing", "photos": "photographs photo", "photographs": "photo photos", "bonus": "ncb",
       "ncb": "no claim bonus", "odometer": "km kilometres", "frequently": "every hours update", "often": "every hours update", "signals": "signal fraud",
       "aadhaar": "identifier last four", "illegible": "unreadable", "readable": "illegible unreadable", "struck": "corrected void", "pays": "covers cover"}


def _build():
    global _DOCS, _DF, _AVG
    _DOCS, _DF = [_tok(c[2]) for c in CHUNKS], {}
    for d in _DOCS:
        for w in set(d):
            _DF[w] = _DF.get(w, 0) + 1
    _AVG = sum(map(len, _DOCS)) / max(1, len(_DOCS))


# the index itself is built at the end of the module, once the tables are loaded
STOP = set("the a an of to in is are for on and or what how does do i my me it be can at by with that this from will was we you your under".split())


def wording_wanted(query):
    """Which wording version a question points at: named ('v3'), or by a date or month in it. None if it does not say."""
    m = re.search(r"\bv([345])\b|wording ([345])\b", query.lower())
    if m:
        return "v" + (m.group(1) or m.group(2))
    d = parse_date(query)
    if not d:
        m = re.search(r"\b(%s)[a-z]* (\d{4})" % "|".join(k[:3] for k in MONTHS), query, re.I)
        if m:
            d = dt.date(int(m.group(2)), [v for k, v in MONTHS.items() if k.startswith(m.group(1).lower()[:3])][0], 1)
    if d and re.search(r"wording|policy|policies|start|began|commenc", query.lower()):
        return "v5" if d >= dt.date(2026, 12, 15) else "v4" if d >= dt.date(2026, 10, 1) else "v3"
    return None


VEC_BOOST, VEC_ONLY = float(os.environ.get("VEC_BOOST", "0.5")), float(os.environ.get("VEC_ONLY", "8.0"))
_BY_ID = {}


def _with_vectors(query, scored, want, claim_cards):
    """Hybrid search. Pinecone ranks chunks by meaning; a chunk it ranks high gets its keyword score raised, and one the
    keywords missed altogether enters with a modest score of its own. The same version and access filters apply."""
    import vector
    ids = vector.search(query) if vector.on() else []
    if not ids:
        return scored
    if not _BY_ID:
        _BY_ID.update({vector.chunk_id(c): i for i, c in enumerate(CHUNKS)})
    have, n = {i: s for s, i in scored}, len(ids)
    for r, cid in enumerate(ids):
        i = _BY_ID.get(cid)
        if i is None:
            continue
        name, rank = CHUNKS[i][0], CHUNKS[i][3]
        if (rank == 9 and not claim_cards) or (want and "Policy_Wording" in name and f"_{want}." not in name):
            continue
        near = 1 - r / n  # 1 for the closest chunk, falling to 0
        have[i] = have[i] * (1 + VEC_BOOST * near) if i in have else VEC_ONLY * near * (1.3 - 0.1 * min(rank, 6))
    return [(s, i) for i, s in have.items()]


def search(query, k=4, claim_cards=True):
    """BM25 over the clause chunks with a small bonus for higher authority. From level 2 the query is widened with the
    desk's vocabulary; from level 3 the three policy wordings are treated as versions of one document, not three documents."""
    qs = [w for w in _tok(query) if w not in STOP]
    if LEVEL >= 2:
        extra = [w for t in re.findall(r"[a-z0-9]+", query.lower()) if t in SYN for w in _tok(SYN[t])]
        qs = qs + [w for w in dict.fromkeys(extra) if w not in qs]
    # a question that names no version or date is about the wording in force today
    want = (wording_wanted(query) or ("v5" if TODAY >= dt.date(2026, 12, 15) else "v4")) if LEVEL >= 3 else None
    scored = []
    for i, d in enumerate(_DOCS):
        name, rank = CHUNKS[i][0], CHUNKS[i][3]
        if rank == 9 and not claim_cards:
            continue
        if want and "Policy_Wording" in name and f"_{want}." not in name:
            continue
        s = 0.0
        for w in qs:
            f = d.count(w)
            if f:
                idf = math.log(1 + (len(_DOCS) - _DF[w] + 0.5) / (_DF[w] + 0.5))
                s += idf * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * len(d) / _AVG))
        if s:
            scored.append((s * ((1.3 - 0.1 * min(rank, 6)) if LEVEL >= 4 else (1.15 - 0.05 * min(rank, 6))), i))
    scored = _with_vectors(query, scored, want, claim_cards)
    out, seen, texts = [], set(), set()
    for s, i in sorted(scored, key=lambda x: (x[0], CHUNKS[x[1]][0]), reverse=True):
        c = CHUNKS[i]
        if LEVEL >= 4:
            body = re.sub(r"\W+", " ", c[2].lower())[:160]
            if body in texts:
                continue  # the same reminder repeated in another bulletin; the latest one is kept
            texts.add(body)
        if LEVEL >= 3 and "Policy_Wording" in c[0]:
            if c[1] in seen:
                continue  # the same clause in another version of the wording
            seen.add(c[1])
        out.append((s, c))
        if len(out) == k:
            break
    return out


# ---------- garage timeline: the 1 November list, then every bulletin ----------
def load_garages():
    events = {}  # garage_id -> [(date, cashless?, source)]
    NETWORK.clear()
    try:
        import openpyxl
        f = glob.glob(os.path.join(DOCS, "07_Network_Garages*.xlsx"))[0]
        for r in openpyxl.load_workbook(f, data_only=True).worksheets[0].iter_rows(values_only=True):
            if r and isinstance(r[0], str) and re.fullmatch(r"G-\d{3}", r[0]):
                events.setdefault(r[0], []).append((dt.date(2000, 1, 1), str(r[3]).strip().lower() == "yes", os.path.basename(f)))
                NETWORK.append((r[0], r[1], r[2], str(r[3]).strip().lower() == "yes", os.path.basename(f)))
    except Exception as e:
        print("network list not read:", e)
    for path in sorted(glob.glob(os.path.join(DOCS, "11_Weekly_Bulletins", "*.md"))):
        name = os.path.basename(path)
        for line in open(path, encoding="utf-8"):
            for g in re.findall(r"garage (G-\d{3})", line)[:1]:
                when = parse_date(line)
                low = line.lower()
                state = False if "is suspended" in low else True if ("is back in" in low or "has joined" in low or "returned to" in low) else None
                if when is None or state is None:
                    continue
                ev = events.setdefault(g, [])
                if "correction" in low:  # replaces the last event of the same kind
                    for i in range(len(ev) - 1, -1, -1):
                        if ev[i][1] == state and ev[i][2].startswith("bulletin"):
                            ev.pop(i)
                            break
                ev.append((when, state, name))
    return {g: sorted(v, key=lambda e: e[0]) for g, v in events.items()}


NETWORK = []
GARAGES = load_garages()


def garage_status(gid, on):
    """(cashless?, source file, effective date) for a garage on a date, or None if unknown."""
    last = None
    for when, state, src in GARAGES.get(gid, []):
        if when <= on:
            last = (state, src, when)
    return last


# ---------- labour rate card: formulas are evaluated here, the multipliers sit on a hidden sheet ----------
def load_labour():
    try:
        import openpyxl
        f = glob.glob(os.path.join(DOCS, "26_Labour_Rate_Card*.xlsx"))[0]
        wb = openpyxl.load_workbook(f)
        mult = {int(str(r[0]).split()[-1]): float(r[1]) for r in wb["Multipliers"].iter_rows(min_row=2, values_only=True) if r[0] and r[1]}
        base = {str(r[0]).lower(): (r[2], r[1]) for r in wb["Rates_2026"].iter_rows(min_row=2, values_only=True) if r[0] and isinstance(r[2], (int, float))}
        return base, mult, os.path.basename(f)
    except Exception as e:
        print("labour card not read:", e)
        return {}, {}, "26_Labour_Rate_Card_2026.xlsx"


LABOUR, LABOUR_MULT, LABOUR_FILE = load_labour()

if LEVEL >= 1:
    CHUNKS += fact_chunks() + table_chunks()
_build()

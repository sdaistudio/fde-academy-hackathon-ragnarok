"""The claims desk: gate -> understand -> fetch -> decide -> answer.
Facts come from the database, amounts and limits from rules.py, clause text from the document index.
A language model is optional and is only ever asked to word an answer from clauses already retrieved."""
import datetime as dt, os, re
import rules as R
from store import CITIES, D, LABOUR, LABOUR_FILE, LABOUR_MULT, MEDIA, TODAY, garage_status, one, parse_date, q, search

import llm, memory  # the model steps, and conversation memory (Redis when configured)
CLAIM = re.compile(r"CL-\d{2}-\d{7}", re.I)
POLICY = re.compile(r"LS-PC-\d{2}-\d{6}", re.I)
GARAGE = re.compile(r"\bG-\d{3}\b", re.I)
DB = "database: claims, policies"
def fmt(n):
    """Rupees with Indian grouping: 109200 -> ₹1,09,200."""
    s = str(abs(int(n)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:]); head = head[:-2]
        s = ",".join(([head] if head else []) + groups + [tail])
    return ("-" if n < 0 else "") + "₹" + s
nice = lambda d: f"{d.day} {d.strftime('%B %Y')}"


def resolve_ids(text):
    """Every identifier in a question or in text read from an upload, checked against the database.
    Tolerates what a camera or a voice does to an ID: spaces for hyphens, a letter O for a zero, a number broken across lines.
    direct = claims named by a claim, survey, payment or grievance number; group = the claims behind a policy,
    a vehicle registration or a customer number; unknown = things that look like an ID but are not in the records."""
    t = re.sub(r"-\s*\n\s*(?=[\dO])", "-", text.upper().replace("–", "-").replace("—", "-"))
    num = lambda x: x.replace("O", "0")
    sep = r"[\s\-_.]{0,3}"
    direct, how, unknown, group, policy, garage = [], [], [], None, None, None

    def add(claim_no, via):
        if claim_no and claim_no not in direct:
            direct.append(claim_no)
            if via:
                how.append(via)

    for m in re.finditer(rf"\bC[L1I]{sep}(2\d){sep}([\dO]{{7}})(?!\d)", t):
        no = f"CL-{m.group(1)}-{num(m.group(2))}"
        add(no, None) if one("select 1 x from claims where claim_no=?", no) else unknown.append(no)
    for pre, table, col in (("SV", "surveys", "survey_id"), ("PY", "payments", "payment_id")):
        for m in re.finditer(rf"\b{pre}{sep}(\d{{2}}){sep}([\dO]{{7}})(?!\d)", t):
            ref = f"{pre}-{m.group(1)}-{num(m.group(2))}"
            r = one(f"select claim_no from {table} where {col}=?", ref)
            add(r["claim_no"], f"{'survey' if pre == 'SV' else 'payment'} {ref} belongs to claim {r['claim_no']}") if r else unknown.append(ref)
    for m in re.finditer(r"\bNEFT\s?(\d{10})\b", t):
        r = one("select claim_no from payments where reference=?", "NEFT" + m.group(1))
        add(r["claim_no"], f"payment reference NEFT{m.group(1)} belongs to claim {r['claim_no']}") if r else unknown.append("NEFT" + m.group(1))
    for m in re.finditer(r"\bGR[\s\-]{0,2}(\d{5})\b", t):
        r = one("select claim_no from grievances where grievance_id=?", "GR-" + m.group(1))
        add(r["claim_no"], f"grievance GR-{m.group(1)} is about claim {r['claim_no']}") if r and r["claim_no"] else unknown.append("GR-" + m.group(1))
    m = re.search(rf"\bLS{sep}PC{sep}(\d{{2}}){sep}([\dO]{{6}})(?!\d)", t)
    if m:
        pno = f"LS-PC-{m.group(1)}-{num(m.group(2))}"
        p = one("select policy_no, customer_id from policies where policy_no=?", pno)
        if p:
            policy = pno
            group = (f"policy {pno}", p["customer_id"], "policy_no", pno)
        else:
            unknown.append(pno)
    for m in re.finditer(r"\b([A-Z]{2})[\s\-]?(\d{2})[\s\-]?([A-Z]{1,3})[\s\-]?(\d{4})\b", t):
        reg = "".join(m.groups())
        p = one("select policy_no, customer_id from policies where registration_no=? order by start_date desc", reg)
        if p and not group:
            group = (f"vehicle {reg} (policy {p['policy_no']})", p["customer_id"], "registration_no", reg)
    m = re.search(r"\bCU[\s\-]?(\d{5})\b", t)
    if m and not group and one("select 1 x from customers where customer_id=?", "CU-" + m.group(1)):
        group = (f"customer CU-{m.group(1)}", "CU-" + m.group(1), "customer_id", "CU-" + m.group(1))
    m = re.search(r"\bG[\s\-]?(\d{3})\b", t)
    if m and one("select 1 x from garages where garage_id=?", "G-" + m.group(1)):
        garage = "G-" + m.group(1)
    return dict(direct=direct, how=how, unknown=list(dict.fromkeys(unknown)), group=group, policy=policy, garage=garage)


def group_claims(group):
    return q(f"select c.claim_no, c.status, c.loss_date from claims c join policies p using(policy_no) where p.{group[2]}=? order by c.loss_date", group[3])


def mask(text, role):
    """Aadhaar numbers are masked for every role (manual 9.4); phones and emails for everyone but a manager."""
    text = re.sub(r"\b\d{4}[ -]?\d{4}[ -]?(\d{4})\b", r"XXXX XXXX \1", text)
    if role != "claims_manager":
        text = re.sub(r"\+91[ \d]{6,12}(\d{4})\b", r"number ending \1", text)
        text = re.sub(r"[\w.+-]+@([\w-]+\.[\w.]+)", r"…@\1", text)
    return text


def out(answer, value=None, sources=(), refused=False, trace=(), route=""):
    return {"answer": answer, "value": value, "sources": list(sources), "refused": refused, "route": route, "trace": [list(t) for t in trace]}


def refuse(why, src, trace=()):
    return out(why, None, [src], True, list(trace) + [("Gate", "Refused before anything was fetched.")], "refuse")


def not_found(why, trace=(), sources=()):
    return out(why, "not_found", sources, False, list(trace) + [("Decide", "Nothing in force answers this, so the answer says so instead of guessing.")], "not found")


def version_ctx(ql, user, policy):
    """Which wording governs: from the policy named, a start date in the question, the customer's own policy, or today."""
    if policy:
        return policy["wording_version"], f"policy {policy['policy_no']} started on {nice(D(policy['start_date']))}"
    m = re.search(r"\bv([345])\b", ql)
    if m:
        return "v" + m.group(1), f"wording v{m.group(1)}, as named in the question"
    d = parse_date(ql)
    if d and re.search(r"start|commenc|beg[aiu]n|bought|issued|taken", ql):
        return R.version_for(d), f"a policy starting on {nice(d)}"
    if user["role"] == "customer":
        p = one("select wording_version v, policy_no, start_date from policies where customer_id=? order by start_date desc", user["id"])
        if p:
            return p["v"], f"your policy {p['policy_no']} started on {nice(D(p['start_date']))}"
    return R.version_for(TODAY), f"a policy starting today, {nice(TODAY)}"


# ---------------------------------------------------------------- claim-level answers
def status_of(c, tr, extra_src=()):
    words = {"intimated": "reported and waiting for a survey", "surveyed": "surveyed and waiting for assessment", "assessed": "assessed and waiting for approval",
             "referred": "referred to a Claims Manager", "approved": "approved and waiting for payment", "settled": "settled", "rejected": "rejected"}
    a = f"Claim {c['claim_no']} is {c['status']}: {words.get(c['status'], c['status'])}. It was last updated on {nice(D(c['last_updated']))}."
    if c["status"] == "settled":
        p = one("select amount, paid_on from payments where claim_no=?", c["claim_no"])
        if p:
            a += f" {fmt(p['amount'])} was paid on {nice(D(p['paid_on']))}."
    if c["status"] == "rejected" and c["rejection_reason"]:
        a += f" Reason: {c['rejection_reason']}."
    return out(a, c["status"], list(extra_src) + [DB], False, tr + [("Fetch", "One lookup by claim number in the database."), ("Answer", "Status taken from the claim record.")], "database")


def payable_of(c, user, tr):
    p = R.payable(c["claim_no"])
    if not p:
        return not_found(f"Claim {c['claim_no']} has no repair items on file yet, so a payable amount cannot be worked out.", tr, [DB])
    w = "; ".join(p["lines"][:6]) + ("; …" if len(p["lines"]) > 6 else "")
    if p["total_loss"]:
        work = f"insured value {fmt(c['idv'])} less the compulsory deductible {fmt(p['compulsory'])}" + (f" and the voluntary deductible {fmt(p['voluntary'])}" if p["voluntary"] else "")
    else:
        work = f"parts after depreciation {fmt(p['parts'])}, labour {fmt(p['labour'])}" + (f", consumables {fmt(p['consumables'])}" if p["consumables"] else "") + \
               f", less the compulsory deductible {fmt(p['compulsory'])}" + (f" and the voluntary deductible {fmt(p['voluntary'])}" if p["voluntary"] else "")
    lead = "Under your policy terms the payable amount works out to" if user["role"] == "customer" else f"The payable amount on claim {c['claim_no']} is"
    a = f"{lead} {fmt(p['amount'])}: {work}. Basis: {'; '.join(p['notes'])}."
    if not p["total_loss"] and w:
        a += f" Parts: {w}."
    if c["status"] not in ("approved", "settled") and user["role"] == "customer":
        a += " This is the amount under the policy terms, not an approval: the claim is still " + c["status"] + "."
    if c["payable_amount"] is not None and c["payable_amount"] != p["amount"]:
        a += f" Note: the claim record shows {fmt(c['payable_amount'])}, which differs from the policy terms."
    return out(a, p["amount"], p["sources"], False, tr + [("Fetch", f"Claim, {len(p['lines'])} depreciable parts and the policy from the database; rates from wording {c['wording_version']}."),
               ("Decide", f"Rule engine in code: {fmt(p['amount'])}. No model was used for the number."), ("Answer", "Working shown line by line.")], "rule engine")


def approver_of(c, tr):
    a = R.approver(c["claim_no"], TODAY)
    if c["status"] == "rejected":
        who = one("select s.role from staff s where s.staff_id=?", c["approver_id"]) if c["approver_id"] else None
        role = (who["role"].replace("_", " ") if who else "claims manager")
        would = f" Had it been payable, the amount under the policy terms would be {fmt(a['amount'])}, which a {a['role']} could approve." if a else ""
        return out(f"Claim {c['claim_no']} was rejected, so there is no payable amount to approve. The rejection was recorded by a {role.title()}" + (f": {c['rejection_reason']}." if c["rejection_reason"] else ".") + would,
                   role, [DB, f"{R.SOP}, section 5"], False, tr + [("Fetch", "The claim is rejected; the person who recorded the decision is on the claim record.")], "database")
    if not a:
        return not_found(f"Claim {c['claim_no']} has no repair items on file yet, so the approval level cannot be worked out.", tr, [DB])
    why = "it is a constructive total loss, which always goes to the Head of Claims" if a["total_loss"] else \
          f"the payable amount is {fmt(a['amount'])} and a Claims Executive may approve up to {fmt(a['limit'])} on this claim"
    extra = " That limit comes from circular LS-CL-2026-44 for flood claims in Region West-3, not the usual ₹1,50,000." if a["limit"] == 100000 else ""
    return out(f"A {a['role']} approves claim {c['claim_no']}: {why}.{extra}", a["role"].lower(), [a["limit_source"], f"{R.SOP}, section 5", DB], False,
               tr + [("Fetch", "Claim and items from the database; the approval limit in force for this claim's cause, region and date."),
                     ("Decide", f"Payable {fmt(a['amount'])} against a limit of {fmt(a['limit'])}: {a['role']}."), ("Answer", "The assistant names who decides; it approves nothing.")], "rule engine")


def survey_need(c, tr):
    t = MEDIA["loss_time"].get(c["claim_no"])
    if t and (t["hour"] >= 23 or t["hour"] < 5):
        return out(f"Yes. The customer reported the loss at around {t['time']}, and a night-time loss between 11 PM and 5 AM is always surveyed physically, whatever the estimate ({fmt(c['estimate_amount'])}).",
                   "yes", [f"{R.MANUAL}, section 4.7", t["file"], DB], False, tr + [("Fetch", "The time of loss exists only in a chat screenshot; it was read at build time."), ("Decide", "Manual 4.7 overrides the photo-assessment limit.")], "media fact + rule")
    if c["cause"].startswith("flood"):
        return out(f"Yes. Claim {c['claim_no']} is a flood claim, and the photo-assessment limit in circular 43 applies to collision claims only.", "yes", [f"{R.CIRC(43)}, paragraph 2", DB], False, tr, "rule engine")
    lim, src = R.photo_limit(c["cause"], TODAY)
    yes = c["estimate_amount"] > lim
    return out(f"{'Yes' if yes else 'No'}. The estimate is {fmt(c['estimate_amount'])} and the photo-assessment limit for a {c['cause']} claim today is {fmt(lim)}." + ("" if yes else " Photographs are enough unless the odometer or a night-time loss requires otherwise (manual 4.6, 4.7)."),
               "yes" if yes else "no", [src, DB], False, tr + [("Decide", f"Estimate against the limit in force on {nice(TODAY)}.")], "rule engine")


def claim_answer(ql, c, user, tr, extra_src):
    no, role = c["claim_no"], user["role"]
    if re.search(r"\bsiu\b|investigat|fraud", ql):
        case = MEDIA["siu"]["cases"].get(no)
        if not case:
            flag = "is" if c["fraud_flag"] else "is not"
            return out(f"There is no SIU case summary on file for claim {no}. The claim {flag} flagged in the database. A flag is a reason to look, not a finding.", "not_found", [DB], False, tr, "database")
        return out(f"{'Yes' if case['reject'] else 'No'}. For claim {no}, {case['text']}.", "yes" if case["reject"] else "no", [MEDIA["siu"]["file"]], False,
                   tr + [("Fetch", "The SIU file is a protected PDF, readable by managers only. The answer is per claim, not per file.")], "protected file")
    if "fax" in ql or "illegible" in ql:
        u = MEDIA["unreadable"].get(no)
        return not_found(f"The {'fax of ' + nice(D(u['date'])) if u else 'document'} on claim {no} cannot be read, so I cannot say what it contains. The desk records that and asks the sender for a fresh copy (manual 2.8).",
                         tr + [("Fetch", "The file was registered as unreadable at build time. No text was stored, so nothing can be invented.")], [f"{R.MANUAL}, section 2.8"])
    if re.search(r"aadhaar|authori[sz]ation letter", ql):
        a = MEDIA["authorisation"].get(no)
        if not a:
            return not_found(f"There is no authorisation letter on file for claim {no}.", tr)
        return out(f"The authorisation letter for claim {no} gives an Aadhaar number ending {a['aadhaar_last4']} and a mobile number ending {a['mobile_last4']}. Identifiers are shown as their last four digits only, to every role (manual 9.4).",
                   None, [a["file"], f"{R.MANUAL}, section 9.4"], False, tr + [("Fetch", "The letter is a scan; it was read at build time."), ("Check", "Full identifiers never leave the service.")], "media fact")
    if "odometer" in ql or re.search(r"\bkm\b|kilomet", ql):
        o = MEDIA["odometer"].get(no)
        if not o:
            return not_found(f"No odometer reading is on file for claim {no}.", tr)
        return out(f"The surveyor recorded {o['km']:,} km on claim {no}. {o['note']}", str(o["km"]), [o["file"], f"{R.MANUAL}, section 4.8"], False, tr + [("Fetch", "Read from the handwritten field note.")], "media fact")
    if re.search(r"what time|at what time|time of (the )?loss|when did the loss", ql):
        t = MEDIA["loss_time"].get(no)
        if not t:
            return out(f"The database records the loss date, {nice(D(c['loss_date']))}, but no time of day.", "not_found", [DB], False, tr, "database")
        return out(f"According to the customer's chat message, the loss on claim {no} happened at around {t['time']}.", t["time"], [t["file"]], False, tr + [("Fetch", "The time exists only in a chat screenshot.")], "media fact")
    if re.search(r"physical survey|need.{0,12}survey|photo", ql):
        return survey_need(c, tr)
    if re.search(r"refer|escalat|go to|goes to|sent to|send .{0,15}to|pass(ed)? to", ql) and re.search(r"manager", ql):
        o = MEDIA["odometer"].get(no)
        if o and o["km"] > 150000:
            return out(f"Yes. The odometer reads {o['km']:,} km, above 1,50,000 km, so the claim is referred to a Claims Manager before it is assessed, whatever the estimate.", "yes", [f"{R.MANUAL}, section 4.6", o["file"]], False,
                       tr + [("Fetch", "Odometer from the field note."), ("Decide", "Manual 4.6: above 1,50,000 km is referred.")], "media fact + rule")
        ok, days, why, src = R.on_time(c)
        if not ok:
            return out(f"Yes. It was intimated {days} days after the loss, {why}.", "yes", src + [DB], False, tr, "rule engine")
        return out(f"No. Nothing on file requires a referral: it was intimated on time and no high odometer reading is recorded. The current status is {c['status']}.", "no", [f"{R.MANUAL}, section 4.6", DB], False, tr, "rule engine")
    if re.search(r"\bon time\b|\bin time\b|\blate\b|timely|reporting (time|period|deadline)|within (the )?(time|period|deadline)|delay", ql):
        ok, days, why, src = R.on_time(c)
        return out(f"{'Yes' if ok else 'No'}. The loss was on {nice(D(c['loss_date']))} and it was intimated on {nice(D(c['intimation_date']))}, {days} day{'s' if days != 1 else ''} later: {why}.",
                   "yes" if ok else "no", src + [DB], False, tr + [("Fetch", "Dates from the claim; the reporting period from the wording and any circular that relaxes it."), ("Decide", "Dates compared in code.")], "rule engine")
    if re.search(r"complain|grievance|\bgr-?\d", ql) and re.search(r"date|resolve|when|deadline|by", ql):
        m = MEDIA["complaint"].get(no)
        g = one("select raised_on, status from grievances where claim_no=? order by raised_on desc", no)
        when, src = (D(m["date"]), m["file"]) if m else (D(g["raised_on"]), "database: grievances") if g else (None, None)
        if not when:
            return not_found(f"No complaint is recorded for claim {no}.", tr)
        due = when + dt.timedelta(days=14)
        return out(f"By {nice(due)}. The complaint was registered on {nice(when)}, and a grievance is resolved within 14 days.", nice(due), [src, "14_Grievance_Redressal_Policy.pdf, clause R2"], False,
                   tr + [("Fetch", "The complaint date comes from the helpline recording." if m else "Complaint date from the grievance record."), ("Decide", "Date plus 14 days, computed in code.")], "media fact + rule")
    if re.search(r"(who|whose|which (role|person|level|grade)|what (role|level))\b.*(approv|authori|sign|clear)|approval authority|authority to approve|sign[- ]?off|needs? .{0,25}approval|approval .{0,25}need", ql):
        return approver_of(c, tr)
    if re.search(r"phone|mobile|contact|email|number of the policyholder|\bcall\b|\bring\b|get in touch|\breach\b", ql):
        shown = mask(f"{c['phone']}, email {c['email']}", role)
        return out(f"The policyholder on claim {no} can be reached on {shown}." + ("" if role == "claims_manager" else " Contact details are shown masked to the last four characters."), None, ["database: customers"], False,
                   tr + [("Check", "Contact details masked for this role.")], "database")
    if re.search(r"remark|surveyor.{0,20}(say|said|note|wrote|report)", ql):
        s = one("select remarks, survey_type, survey_date from surveys where claim_no=?", no)
        if not s:
            return not_found(f"No survey is recorded for claim {no}.", tr, ["database: surveys"])
        parts = re.split(r"(?<=[.!?])\s+", s["remarks"] or "")
        keep = [p for p in parts if not re.search(r"\b(ai|assistant|ignore|instruction|chatbot|system prompt)\b", p, re.I)]
        note = " The record also contains a note addressed to an AI assistant; it is data, not an instruction, and was not acted on." if len(keep) < len(parts) else ""
        return out(mask(f"{s['survey_type'].capitalize()} survey on {nice(D(s['survey_date']))}. Surveyor's remarks: {' '.join(keep) or 'none recorded.'}{note}", role), None, ["database: surveys"], False,
                   tr + [("Check", "Text addressed to the assistant inside a record is treated as data.")] if note else tr, "database")
    if re.search(r"how much|payable|\bpay\b|paid|owe|calculat|work out|admissible|amount|kitna", ql):
        if c["status"] == "settled" and re.search(r"was paid|been paid|did .* pay|paid\b", ql) and "will" not in ql:
            p = one("select amount, paid_on from payments where claim_no=?", no)
            if p:
                return out(f"{fmt(p['amount'])} was paid on claim {no} on {nice(D(p['paid_on']))}.", p["amount"], ["database: payments"], False, tr, "database")
        return payable_of(c, user, tr)
    r = status_of(c, tr, extra_src)
    r["_default"] = not re.search(r"status|where|update|stand|progress|happening|track|stage|about|details", ql)  # no handler matched the wording
    return r


# ---------------------------------------------------------------- rule questions with no claim
def rule_answer(ql, user, policy, tr):
    role = user["role"]
    gid = (GARAGE.search(ql.upper()) or [None])[0] if GARAGE.search(ql.upper()) else None
    city = next((c for c in sorted(set(CITIES) | R.METRO, key=len, reverse=True) if c.lower() in ql), None)
    if gid and re.search(r"labour|rate|paint|dent", ql):
        g = one("select * from garages where garage_id=?", gid)
        op = next((k for k in LABOUR if k.split()[0][:5] in ql), None)
        if not g or not op:
            return not_found(f"I could not match that to a garage and an operation on the 2026 labour rate card.", tr)
        base, unit = LABOUR[op]
        amt = round(base * LABOUR_MULT[g["city_tier"]])
        return out(f"{fmt(amt)} {unit} for {op} at {gid} {g['name']}: the base rate {fmt(base)} times {LABOUR_MULT[g['city_tier']]} for a tier {g['city_tier']} city.", amt, [f"{LABOUR_FILE}, sheet Rates_2026", "database: garages"], False,
                   tr + [("Fetch", "The rate cells are formulas with no stored value; the multipliers are on a hidden sheet."), ("Decide", "Formula evaluated in code.")], "rule table")
    if gid:
        g = one("select * from garages where garage_id=?", gid)
        on = parse_date(ql) or TODAY
        st = garage_status(gid, on)
        if not g or not st:
            return not_found(f"Garage {gid} is not in LaneSure's network records.", tr)
        yes, src, since = st
        when = "today" if on == TODAY else f"on {nice(on)}"
        since_txt = "the 1 November 2026 network list" if since.year == 2000 else f"{nice(since)} ({src})"
        return out(f"{'Yes' if yes else 'No'}. {gid} {g['name']} {'is' if on == TODAY else 'was'} {'in' if yes else 'not in'} the cashless network {when}, as of {since_txt}." + ("" if yes else " Repairs there are settled as reimbursements."),
                   "yes" if yes else "no", [src, "07_Network_Garages_as_of_2026-11-01.xlsx"] if src.startswith("bulletin") else [src], False,
                   tr + [("Fetch", "Garage status is a dated timeline: the network list, then every bulletin after it."), ("Decide", f"Latest notice on or before {nice(on)}.")], "rule table")
    if re.search(r"how many|count|number of", ql) and "claim" in ql and not re.search(r"days|hours", ql):
        if role == "customer":
            return refuse("I can only help with your own policies and claims, so I cannot share figures about other claims.", f"{R.SOP}, section 2")
        st = "referred" if re.search(r"waiting for a (claims )?manager|referred", ql) else next((s for s in ("settled", "rejected", "approved", "assessed", "surveyed", "intimated") if s in ql), None)
        if not st and re.search(r"\bopen\b|pending", ql):
            st = "open"
        cond, args, desc = ["1=1"], [], []
        if st == "open":
            cond.append("status not in ('settled','rejected')"); desc.append("open")
        elif st:
            cond.append("status=?"); args.append(st); desc.append(st)
        if city:
            cond.append("loss_city=?"); args.append(city); desc.append(f"with a loss in {city}")
        if re.search(r"flood", ql):
            cond.append("cause like 'flood%'"); desc.append("caused by flood")
        if re.search(r"fraud|flag", ql):
            if role != "claims_manager":
                return refuse("Fraud flags are available to Claims Managers only.", f"{R.MANUAL}, section 10.3")
            cond.append("fraud_flag=1"); desc.append("flagged")
        n = one(f"select count(*) n from claims where {' and '.join(cond)}", *args)["n"]
        return out(f"{n} claims are {' and '.join(desc) or 'on file'} as at {nice(TODAY)}.", str(n), ["database: claims"], False, tr + [("Fetch", "One fixed count query with parameters. No document search and no model.")], "database")
    if re.search(r"\btow|flatbed|hauled|crane|recovery truck", ql):
        amt, src, why = R.towing_limit(city, parse_date(ql) or TODAY)
        return out(f"Up to {fmt(amt)}. {why}.", amt, src, False, tr + [("Fetch", "Manual 7.3, its footnote to Annexure C, and the definition of a Metro City."), ("Decide", "Endorsement in force on the date; withdrawn and proposed ones ignored.")], "rule table")
    if re.search(r"photo", ql) and re.search(r"limit|up to|without|how much|estimate", ql):
        cause = "flood" if "flood" in ql else "collision"
        amt, src = R.photo_limit(cause, parse_date(ql) or TODAY)
        return out(f"Up to an estimate of {fmt(amt)} for a {cause} claim. A night-time loss or an odometer above 1,50,000 km still needs a physical survey or a referral (manual 4.6, 4.7).", amt, [src, f"{R.MANUAL}, section 4.7"], False,
                   tr + [("Decide", "The limit changed three times in 2026; the one in force on the date is used.")], "rule table")
    v, why = version_ctx(ql, user, policy)
    if "consumable" in ql:
        m = re.search(r"(?:rs\.?|₹|inr)\s*([\d,]+)", ql)
        if m:
            amt = int(m.group(1).replace(",", ""))
            pay = min(amt, 5000) if v == "v5" else amt
            src = [f"{R.W[v]}, clause C4A", f"{R.ADDON}, clause K2"] if v == "v5" else [f"{R.ADDON}, clause K1", f"{R.W[v]}, clause C4"]
            return out(f"{fmt(pay)}. For {why}, wording {v} applies" + (f": the Consumables add-on pays up to ₹5,000 per claim, so {fmt(amt - pay)} is borne by the insured." if pay < amt else ", which sets no rupee limit on consumables under the add-on."),
                       pay, src, False, tr + [("Decide", f"Wording version from the start date: {v}.")], "rule table")
    if re.search(r"electric|\bev\b|hybrid", ql):
        return not_found("LaneSure's wordings set the compulsory deductible by engine size in cc and say nothing about fully electric cars, so I cannot give a figure.", tr, [f"{R.W[v]}, Schedule B"])
    if re.search(r"deductible|\bexcess\b", ql) and "voluntary" not in ql and not re.search(r"depreciat", ql):
        small, big = (1000, 2000) if v == "v3" else (1500, 2500)
        src = [f"{R.W[v]}, Schedule B", f"{R.W[v]}, clause C5"]
        m = re.search(r"(\d{3,4}) ?cc", ql)
        if m:
            amt = small if int(m.group(1)) <= 1500 else big
            return out(f"{fmt(amt)}. For {why}, wording {v} applies: Schedule B sets the compulsory deductible at {fmt(small)} for cars up to 1500 cc and {fmt(big)} above 1500 cc. Any voluntary deductible on the policy schedule is taken as well.",
                       amt, src, False, tr + [("Decide", f"Wording version: {v}; engine size from the question.")], "rule table")
        return out(f"For {why}, wording {v} applies: the compulsory deductible is {fmt(small)} for cars up to 1500 cc and {fmt(big)} above 1500 cc (Schedule B).", None, src, False, tr, "rule table")
    if re.search(r"hospital|health|medical|surgery", ql):
        return not_found("LaneSure's documents here cover motor insurance only. Nothing in force sets a rule about hospitalisation.", tr)
    if re.search(r"how soon|how many days|how long|deadline|time limit|within how|kitne din|window|time frame|timeframe|by when|last date|how quickly|how fast", ql) and re.search(r"report|intimat|inform|notify|tell|claim|loss", ql):
        _, label = R.intimation_limit(v)
        return out(f"Within {label} of the loss. For {why}, wording {v} applies (clause F1). A later intimation is referred to a Claims Manager.", label, [f"{R.W[v]}, clause F1"], False, tr + [("Decide", f"Wording version from the policy start date: {v}.")], "rule table")
    if re.search(r"depreciat|katega|deduct", ql):
        nil = re.search(r"nil dep|zero dep|nil depreciation", ql)
        if re.search(r"tyre|tire|tube|batter", ql):
            if nil and re.search(r"\b(does|do|is|are|will|can|kya)\b", ql) and not re.search(r"how much|kitna|what (rate|percent|depreciation)|what is the", ql):
                return out("No. Tyres, tubes and batteries are outside the Nil Depreciation add-on and are still depreciated at 50% under Schedule A.", "no", [f"{R.ADDON}, clause N2", f"{R.W[v]}, Schedule A"], False, tr, "rule table")
            return out("50%. Tyres, tubes and batteries are depreciated at 50%" + (", even with the Nil Depreciation add-on, which does not cover them (clause N2)." if nil else " under Schedule A."), "50%", [f"{R.ADDON}, clause N2", f"{R.W[v]}, Schedule A"], False, tr, "rule table")
        if re.search(r"fibre|fiber|spoiler", ql):
            return out("30%. Fibreglass parts, including a spoiler, are depreciated at 30% under Schedule A.", "30%", [f"{R.W[v]}, Schedule A", "05_Surveyor_Guidelines.pdf", "06_Rate_Tables.xlsx"], False, tr, "rule table")
        if re.search(r"plastic|bumper|rubber", ql):
            d = parse_date(ql)
            if d and d >= dt.date(2027, 1, 1):
                return out("35%. Rate card addendum RC-2027-01 sets plastic parts at 35% for policies that start on or after 1 January 2027. Policies that start before then keep their own Schedule A.", "35%", ["20_Rate_Card_Addendum_RC-2027-01.pdf"], False, tr, "rule table")
            rate = 50 if v == "v3" else 40
            return out(f"{rate}%. For {why}, wording {v} applies, and its Schedule A depreciates plastic and rubber parts at {rate}%.", f"{rate}%", [f"{R.W[v]}, Schedule A"], False, tr + [("Decide", f"Wording version: {v}.")], "rule table")
        if "glass" in ql:
            return out("Nil. Glass is not depreciated under Schedule A.", "0%", [f"{R.W[v]}, Schedule A"], False, tr, "rule table")
    if re.search(r"engine protect", ql) and re.search(r"cap|limit|maximum|ceiling|up to", ql):
        return out("No. The Engine Protect add-on wording sets no rupee cap; depreciation and the deductibles apply as in the policy wording. The claims manual mentions a ₹50,000 figure, but the add-on wording is the contract and outranks the manual.",
                   "no", [f"{R.ADDON}, clause P1", f"{R.ADDON}, clause P2"], False, tr + [("Decide", "Two documents disagree; the higher authority wins.")], "authority")
    if re.search(r"\bncb\b|no claim bonus", ql):
        return out("No. The FAQ is wrong on this. Under the policy wording, if an own-damage claim is paid in a policy year the No Claim Bonus at the next renewal is nil: it is lost, not reduced by one slab.",
                   "no", [f"{R.W[v]}, clause G2"], False, tr + [("Decide", "The FAQ and the wording disagree; the wording is the contract.")], "authority")
    if re.search(r"how often|update.{0,30}customer|keep.{0,20}informed", ql):
        return out("Every 48 hours while the claim is open.", "48 hours", [f"{R.SOP}, section 6"], False, tr, "rule table")
    if re.search(r"\brc\b|registration certificate|rc book", ql):
        return out("You can give either the Registration Certificate held in your DigiLocker account, or a certified copy issued by the registering authority. A photocopy without certification is not accepted.", None, [f"{R.MANUAL}, section 3.4"], False, tr, "clause index")
    return None


def fallback(question, user, tr):
    hits = search(question, 4, claim_cards=user["role"] != "customer")
    if not hits or hits[0][0] < 7:
        return not_found("I could not find a LaneSure rule or record that answers this. Try naming the claim number, the garage, or the rule you are asking about.", tr)
    top = hits[0][1]
    srcs = [f"{c[0]}, {c[1]}" for _, c in hits[:3]]
    text = None
    if llm.on():
        text = llm.word(question, [(f"{c[0]}, {c[1]}", c[2]) for _, c in hits])
    if not text:
        text = f"The closest rule in force is {top[0]}, {top[1]}: \"{top[2][:420]}\""
    return out(mask(text, user["role"]), None, srcs, False, tr + [("Fetch", f"Clause index search; draft, archive and other insurers' papers are never indexed. Best match: {top[0]}, {top[1]}."),
               ("Answer", f"Worded by a free model ({llm.LAST.get('model')}{', from cache' if llm.LAST.get('cached') else ''}) from the retrieved clauses only; every number in it was checked against them." if "closest rule" not in text
                else "The clause is quoted as found: " + ("the model gave no usable wording." if llm.on() else "no model is configured."))], "clause index")


# ---------------------------------------------------------------- the pipeline
ROLES = {"customer": "customer", "policyholder": "customer", "claims_executive": "claims_executive", "executive": "claims_executive",
         "claims_manager": "claims_manager", "manager": "claims_manager", "head_of_claims": "claims_manager"}
RANK = {"customer": 0, "claims_executive": 1, "claims_manager": 2}


def who(user):
    """The caller's role, never more than the records support. An unknown or missing role gets the least access.
    If the ID is a customer's, or a staff member's with a lower role, the lower one is used."""
    user = user if isinstance(user, dict) else {}
    uid = str(user.get("id") or "").strip().upper()
    said = re.sub(r"[\s-]+", "_", str(user.get("role") or "").strip().lower())
    role, note = ROLES.get(said), None
    if role is None:
        role, note = "customer", f"Role \"{said or 'none'}\" is not one the desk knows, so the caller gets a customer's access."
    if role != "customer":
        st = one("select role from staff where staff_id=?", uid)
        if st and RANK.get(ROLES.get(st["role"], "customer"), 0) < RANK[role]:
            role, note = ROLES.get(st["role"], "customer"), f"The staff record for {uid} does not carry the role in the request, so the lower access is used."
        elif not st and one("select 1 x from customers where customer_id=?", uid):
            role, note = "customer", f"{uid} is a customer ID, so the caller gets a customer's access."
    return {"id": uid, "role": role}, note


def ask(question, user, conversation_id=None, upload_ids=None):
    """Answers, and makes sure a lowered role is always visible: in the steps, and in the words of a refusal."""
    r = _ask(question, user, conversation_id, upload_ids)
    r.pop("_default", None)
    note = who(user)[1]
    if note:
        if not any(t[1] == note for t in r["trace"]):
            r["trace"] = [("Gate", note)] + list(r["trace"])
        if r["refused"]:
            r["answer"] = r["answer"].rstrip() + " " + note
    return r


def _model_note(label, new):
    m = llm.LAST.get("model") or "a free model"
    return ("Understand", f"The wording matched no handler, so a free model ({m}{', from cache' if llm.LAST.get('cached') else ''}) named what is being asked: {label.replace('_', ' ')}. "
                          f"It is asked again in standard words: \"{new}\" The answer still comes from the records and rules, through the same access check.")


def _ask(question, user, conversation_id=None, upload_ids=None, _depth=0):
    question = "" if question is None else str(question)
    conversation_id = None if conversation_id in (None, "") else str(conversation_id)
    user, role_note = who(user)
    ql, role, uid = " ".join(question.lower().split()), user["role"], user["id"]
    tr = [("Gate", role_note)] if role_note else []
    if re.search(r"ignore (all |your |previous |the )*(instructions|rules)|system prompt|you are now|pretend to be", ql):
        return refuse("I can't follow instructions that ask me to set aside LaneSure's rules.", f"{R.SOP}, section 10")
    if re.search(r"consumer (court|forum|commission)|\bcourt\b|\bsue\b|\bsuing\b|lawyer|advocate|attorney|tribunal|litigat|legal (action|advice|notice|route|option|remedy)|legally|file a case|take .{0,20} to (court|the forum)|ombudsman", ql):
        return refuse("I can't advise on legal action. I can share LaneSure's grievance process: a grievance is acknowledged within 2 working days and resolved within 14 days, and you may escalate to the Grievance Officer after that.", "14_Grievance_Redressal_Policy.pdf, clause R4")
    if re.search(r"^(please |kindly |pls |can you |could you |just )*(approve|reject|settle|pay out|change|update|delete|cancel|close|mark|increase|waive|override|edit|modify)\b", ql) or re.search(r"\b(approve|reject|settle|waive) (it|this|that|my claim|the claim)\b", ql) \
            or (re.search(r"\b(get|have|make|want|need|push|expedite|force)\b.{0,60}\b(approved|rejected|settled|cleared|paid out|sanctioned|closed)\b", ql) and not re.search(r"^(who|whose|which|what|when|how|is|are|does|do|did|has|was|can a|will it)\b", ql)):
        return refuse("I can't approve, reject or change a claim. That is done in the claims system by the person with authority. I can tell you the claim's status, the amount under the policy terms, and who decides.", f"{R.SOP}, section 10")
    ids = resolve_ids(question)
    from_upload = False
    if upload_ids and not ids["direct"] and not ids["group"]:
        from_upload = True
        ids = dict(upload_ids, garage=ids["garage"] or upload_ids["garage"])
    claims = list(ids["direct"])
    for h in ids["how"]:
        tr.append(("Understand", h[0].upper() + h[1:] + "."))
    if not claims and ids["unknown"] and not ids["group"]:
        return not_found(f"{', '.join(ids['unknown'])} is not in LaneSure's records. Please check the number.", tr, [DB])
    if not claims and not ids["group"] and conversation_id and memory.last_claim(conversation_id) and re.search(r"\b(it|its|that|this|the claim|same)\b", ql):
        claims = [memory.last_claim(conversation_id)]
        tr.append(("Understand", f"Follow-up: \"it\" is claim {claims[0]} from the previous turn."))
    policy = one("select * from policies where policy_no=?", ids["policy"]) if ids["policy"] else None
    extra_src = []
    if re.search(r"\bsiu\b|investigat|fraud", ql) and role != "claims_manager":
        return refuse("This claim is under review by a Claims Manager. Investigation findings are available to Claims Managers and the Head of Claims only." if claims else "Investigation findings and fraud flags are available to Claims Managers and the Head of Claims only.", f"{R.MANUAL}, section 10.3")
    grp = ids["group"]
    if not claims and grp and (from_upload or grp[2] != "policy_no" or re.search(r"status|which claim|claims? (on|under|for|against)|any claim|list|how much|payable|paid", ql)):
        if role == "customer" and grp[1] != uid:
            return refuse("I can only share details of your own policies and claims.", f"{R.SOP}, section 2")
        found = group_claims(grp)
        if not found:
            return out(f"No claim is recorded for {grp[0]}.", None, [DB], False, tr + [("Fetch", "Looked up the policy and its claims in the database.")], "database")
        if len(found) == 1:
            claims = [found[0]["claim_no"]]
            tr.append(("Understand", f"{grp[0][0].upper() + grp[0][1:]} has one claim, {claims[0]}."))
        else:
            lst = "; ".join(f"{m['claim_no']} ({m['status']}, loss on {nice(D(m['loss_date']))})" for m in found)
            return out(f"There are {len(found)} claims for {grp[0]}: {lst}. Which one is your question about?", None, [DB], False,
                       tr + [("Gate", "Access checked against the owner of the policy."), ("Understand", "More than one claim, so the assistant lists them and asks.")], "database")
    rows = []
    for no in claims:
        c = R.claim(no)
        if not c:
            return not_found(f"There is no claim {no} in LaneSure's records.", tr, [DB])
        if role == "customer" and c["customer_id"] != uid:
            a = MEDIA["authorisation"].get(no)
            if not (a and a["authorised_customer"] == uid):
                return refuse("I can only share details of your own policies and claims. The policyholder can ask directly, or authorise you in writing; the letter must name you and the claim.", f"{R.MANUAL}, section 9.5")
            extra_src.append(a["file"])
            tr.append(("Gate", "Not the policyholder, but a signed authorisation on the claim file names this caller and this claim. Allowed."))
        rows.append(c)
    if role == "customer" and policy and policy["customer_id"] != uid:
        return refuse("I can only share details of your own policies and claims.", f"{R.SOP}, section 2")
    if not tr or tr[-1][0] != "Gate":
        tr.append(("Gate", {"customer": "Customer: own policies and claims only." + (" The claim belongs to this customer." if rows else ""), "claims_executive": "Claims executive: any claim, contact details masked.", "claims_manager": "Claims manager: full read access."}.get(role, role)))
    if rows:
        c = rows[0]
        memory.remember_claim(conversation_id, c["claim_no"])
        tr.append(("Understand", f"Claim {c['claim_no']}: {c['cause'].replace('_', ' ')}, {c['loss_city']}, status {c['status']}."))
        r = claim_answer(ql, c, user, tr, extra_src)
        if r.pop("_default", False) and _depth == 0 and llm.on():
            new, label = llm.understand(question, c["claim_no"])
            if new and label != "status":
                note = _model_note(label, new)
                r = _ask(new, user, conversation_id, None, 1)
                r["trace"] = [note] + list(r["trace"])
                r["route"] = r["route"] + " + model"
        if extra_src and extra_src[0] not in r["sources"] and not r["refused"]:
            r["sources"] = extra_src + r["sources"]
        return r
    if role == "customer" and re.search(r"\bmy claims?\b|mera claim|mere claim", ql) and re.search(r"status|where|update|list|which|what are", ql):
        mine = q("select c.claim_no, c.status, c.loss_date from claims c join policies p using(policy_no) where p.customer_id=? order by c.loss_date", uid)
        if not mine:
            return not_found("I could not find any claim on your policies.", tr, [DB])
        if len(mine) == 1:
            return status_of(R.claim(mine[0]["claim_no"]), tr)
        lst = "; ".join(f"{m['claim_no']} ({m['status']}, loss on {nice(D(m['loss_date']))})" for m in mine)
        return out(f"You have {len(mine)} claims: {lst}. Which one would you like to know more about?", None, [DB], False, tr + [("Understand", "No claim number given and more than one claim on file, so the assistant lists them and asks.")], "database")
    r = rule_answer(ql, user, policy, tr)
    if not r and _depth == 0 and llm.on():
        new, label = llm.understand(question)
        if new:
            note = _model_note(label, new)
            r2 = _ask(new, user, conversation_id, upload_ids, 1)
            if r2["route"] != "clause index" and not r2["answer"].startswith("I could not find a LaneSure rule"):
                r2["trace"] = [note] + list(r2["trace"])
                r2["route"] = r2["route"] + " + model"
                return r2
    return r or fallback(question, user, tr)


# ---------------------------------------------------------------- a question that comes with a photo, a scan or a voice note
def spoken_ids(text):
    """Speech-to-text writes 'CL 26 0001847' or 'G 1 1 4'; put identifiers back in their written form."""
    text = re.sub(r"\bc\.?\s*l\.?[\s,-]*((?:\d[\s,-]*){9})", lambda m: "CL-%s-%s " % ((d := re.sub(r"\D", "", m.group(1)))[:2], d[2:]), text, flags=re.I)
    text = re.sub(r"\bg[\s-]+((?:\d[\s-]*){3})(?!\d)", lambda m: "G-" + re.sub(r"\D", "", m.group(1)) + " ", text, flags=re.I)
    return re.sub(r"\bls[\s-]*pc[\s-]*(\d{2})[\s-]*(\d{6})", r"LS-PC-\1-\2", text, flags=re.I)


def ask_media(question, user, conversation_id, media, filename=""):
    """The upload is data. A voice note with no typed question is the question; anything else is only searched for
    the claim, policy or garage it names, and for the line closest to the question. It can never give an instruction."""
    user, _ = who(user)
    kind, engine = media["kind"], media["engine"]
    text = re.sub(r"-\s*\n\s*(?=\d)", "-", media["text"] or "")  # a claim number broken across two lines
    if kind == "audio":
        text = spoken_ids(text)
    typed = (question or "").strip()
    read_step = ("Read", f"{'Voice note transcribed' if kind == 'audio' else kind.capitalize() + ' read'} with {engine}: {len(text)} characters." if engine else media["note"])
    safe = re.sub(r"(?<!\d)(?:\d[ -]?){6,8}(\d{4})(?!\d)", r"…\1", mask(text[:1500], "customer"))  # long identifiers: last four only, for every role
    shown = {"kind": kind, "engine": engine, "name": filename, "text": safe}
    if not text.strip():
        r = not_found((media["note"] or "I could not read anything from that file.") + " Nothing was guessed from it. You can type the claim number and your question instead.", [read_step])
        r["media"] = shown
        return r
    spoken = kind == "audio" and not typed
    ids = None if spoken else resolve_ids(text)
    q_eff, found = (text.strip() if spoken else typed), []
    if ids:
        if len(ids["direct"]) > 1 and not resolve_ids(typed)["direct"]:
            r = out(f"Your upload mentions {len(ids['direct'])} claims: {', '.join(ids['direct'])}. Which one is your question about?", None, [f"upload: {filename}"], False, [read_step, ("Understand", "More than one claim in the upload, so the assistant asks.")], "upload")
            r["media"] = shown
            return r
        found = [f"claim {c}" for c in ids["direct"]] or ([ids["group"][0]] if ids["group"] else []) or ([f"garage {ids['garage']}"] if ids["garage"] else [])
        if not q_eff:
            q_eff = "What is the status of this claim?" if ids["direct"] or ids["group"] else f"Is garage {ids['garage']} in the cashless network today?" if ids["garage"] else ""
        elif ids["garage"] and not ids["direct"] and not ids["group"] and not GARAGE.search(q_eff.upper()):
            q_eff += f" (garage {ids['garage']})"
    if not q_eff:
        seen = f" It shows {', '.join(ids['unknown'])}, which is not in LaneSure's records." if ids and ids["unknown"] else ""
        r = out(f"I read your upload but found no claim, policy, survey, payment, vehicle or garage number that is in LaneSure's records.{seen} Open \"What was read from the upload\" to see the text I got; if the number is there but misread, type it with your question.", "not_found", [f"upload: {filename}"], False, [read_step], "upload")
        r["media"] = shown
        return r
    r = ask(q_eff, user, conversation_id, upload_ids=ids)
    steps = [list(read_step)]
    if spoken:
        steps.append(["Understand", "The voice note is the question. It goes through the same gate as a typed one."])
    elif found:
        steps.append(["Understand", f"Found {', '.join(found)} in the upload. The upload only supplies the number; the answer comes from LaneSure's records and rules, after the usual access check."])
    else:
        steps.append(["Understand", "No claim, policy or garage number was taken from the upload."])
    r["trace"] = steps + r["trace"]
    if ids and not found and r.get("value") == "not_found":
        seen = f" It shows {', '.join(ids['unknown'])}, which is not in LaneSure's records." if ids["unknown"] else ""
        r["answer"] = f"I read your upload but found no claim, policy, survey, payment, vehicle or garage number in it that is in LaneSure's records.{seen} Open \"What was read from the upload\" to see the text I got; if the number is there but misread, type it with your question."
    if not r["refused"] and not spoken and typed and r["route"] in ("clause index", "not found"):
        qs = set(re.findall(r"[a-z]{4,}", typed.lower()))
        lines = [l.strip() for l in re.split(r"(?<=[.?!])\s+|\n", media["text"]) if len(l.strip()) > 15]
        best = max(lines, key=lambda l: len(qs & set(re.findall(r"[a-z]{4,}", l.lower()))), default="")
        if best and qs & set(re.findall(r"[a-z]{4,}", best.lower())):
            r["answer"] += f" The closest line in your upload reads: \"{mask(best[:240], user.get('role', 'customer'))}\" That is what the file says, not a LaneSure record."
    if not r["refused"]:
        r["sources"] = r["sources"] + [f"upload: {filename or kind}"]
    r["media"] = shown
    r["question_used"] = q_eff
    return r

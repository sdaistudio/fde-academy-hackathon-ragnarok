"""Pinecone as the vector index, beside the keyword search in store.py. Optional: with no PINECONE_API_KEY it is never called.

Pinecone embeds the text itself (an index with an embedded text field), so no embedding model runs in this service.
Build or refresh the index once, after the data changes:   python app/vector.py
Facts about single claims (the hand-seeded cards from scans, images and audio) are not uploaded; they stay local."""
import hashlib, os, time

INDEX = os.environ.get("PINECONE_INDEX", "lanesure-clauses")
NS, FIELD = "__default__", "chunk_text"
_IDX, _DOWN_UNTIL, _SEEN = None, 0.0, {}


def on():
    return bool(os.environ.get("PINECONE_API_KEY")) and not os.environ.get("VECTOR_OFF")


def chunk_id(c):
    return hashlib.sha1(f"{c[0]}|{c[1]}|{c[2]}".encode()).hexdigest()[:20]


def _index():
    global _IDX
    if _IDX is None:
        from pinecone import Pinecone
        _IDX = Pinecone(api_key=os.environ["PINECONE_API_KEY"]).index(name=INDEX)
    return _IDX


def search(query, top_k=20):
    """IDs of the chunks closest in meaning to the query, best first. Empty when Pinecone is off or does not answer."""
    global _DOWN_UNTIL
    if not on() or time.time() < _DOWN_UNTIL or not query.strip():
        return []
    if query in _SEEN:
        return _SEEN[query]
    try:
        res = _index().documents.search(namespace=NS, top_k=top_k, score_by=[{"type": "embed", "fields": [FIELD], "query": query[:1000]}], include_fields=[])
        ids = [m.id for m in res.matches]
    except Exception:
        _DOWN_UNTIL = time.time() + 60  # keyword search carries on alone
        return []
    if len(_SEEN) > 2000:
        _SEEN.clear()
    _SEEN[query] = ids
    return ids


def build():
    import store
    from pinecone import Pinecone, SchemaBuilder
    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
    if not pc.indexes.exists(name=INDEX):
        pc.indexes.create(name=INDEX, schema=SchemaBuilder().add_string_field(FIELD, embed={}).build())
        print("created index", INDEX)
    while not pc.indexes.describe(name=INDEX).status.ready:
        time.sleep(2)
    idx = pc.index(name=INDEX)
    docs = [{"_id": chunk_id(c), FIELD: f"{c[0]}, {c[1]}: {c[2]}"[:2000], "file": c[0], "clause": c[1], "authority": int(c[3])} for c in store.CHUNKS if c[3] != 9]
    for i in range(0, len(docs), 96):
        idx.documents.upsert(namespace=NS, documents=docs[i:i + 96])
        print(f"upserted {min(i + 96, len(docs))} of {len(docs)}")
    print("done; documents are indexed asynchronously, so allow a minute before measuring")


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    env = os.path.join(here, ".env")
    if os.path.exists(env):
        for line in open(env, encoding="utf-8-sig"):
            k, eq, v = line.strip().partition("=")
            if eq and not k.startswith("#") and v.strip():
                os.environ.setdefault(k.strip(), v.strip())
    if not os.environ.get("PINECONE_API_KEY"):
        raise SystemExit("Set PINECONE_API_KEY in app/.env first.")
    build()

"""Conversation memory and the model-answer cache. Redis when REDIS_URL (or KV_URL) is set, so every copy of the
service shares them; otherwise this process's own memory, which is enough for one copy on a laptop."""
import os, time

_CLIENT, _DOWN_UNTIL, LOCAL = None, 0.0, {}
TTL_CONV, TTL_CACHE = 24 * 3600, 7 * 24 * 3600


def url():
    return os.environ.get("REDIS_URL") or os.environ.get("KV_URL") or ""


def client():
    """A Redis client, or None when none is configured or it did not answer in the last minute."""
    global _CLIENT, _DOWN_UNTIL
    if not url() or time.time() < _DOWN_UNTIL:
        return None
    if _CLIENT is None:
        try:
            import redis
            _CLIENT = redis.Redis.from_url(url(), socket_timeout=1.5, socket_connect_timeout=1.5, decode_responses=True)
        except Exception:
            _DOWN_UNTIL = time.time() + 60
            return None
    return _CLIENT


def _call(fn, default=None):
    global _DOWN_UNTIL
    c = client()
    if c is None:
        return default
    try:
        return fn(c)
    except Exception:
        _DOWN_UNTIL = time.time() + 60  # carry on without it rather than fail a question
        return default


def kind():
    return "redis" if _call(lambda c: c.ping(), False) else "process"


def get(key):
    v = _call(lambda c: c.get("desk:" + key))
    return v if v is not None else LOCAL.get(key)


def put(key, value, ttl=TTL_CONV):
    LOCAL[key] = value
    if len(LOCAL) > 5000:
        LOCAL.pop(next(iter(LOCAL)))
    _call(lambda c: c.set("desk:" + key, value, ex=ttl))


def last_claim(conversation_id):
    return get(f"conv:{conversation_id}") if conversation_id else None


def remember_claim(conversation_id, claim_no):
    if conversation_id:
        put(f"conv:{conversation_id}", claim_no)

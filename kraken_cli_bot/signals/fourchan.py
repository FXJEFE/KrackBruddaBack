"""4chan /biz/ read-only JSON API (a.4cdn.org). Public, no login."""
import time

from signals.config import redact
from signals.models import clip, missing, present
from signals.textfeat import bot_shill_flags, lexicon_score, shill_ratio, zscore

CATALOG = "https://a.4cdn.org/biz/catalog.json"
THREAD = "https://a.4cdn.org/biz/thread/{no}.json"


def enabled():
    return True


def collect(symbol, http, now=None, history=None, max_threads=8):
    now = time.time() if now is None else now
    needle = symbol.upper()
    cash = "$" + needle
    try:
        catalog = http.get_json(CATALOG, host="a.4cdn.org")
    except Exception as e:
        return missing("fourchan", "sentiment", symbol, error=redact(e), observed_at=now)
    hits = []
    for page in catalog or []:
        for th in page.get("threads") or []:
            blob = " ".join(str(x) for x in (th.get("sub"), th.get("com"), th.get("semantic_url")) if x).upper()
            if needle in blob or cash in blob:
                hits.append(th)
    hits = hits[:max_threads]
    posts = []
    for th in hits:
        posts.append({
            "text": " ".join(x for x in (th.get("sub"), th.get("com")) if x),
            "author": str(th.get("no")),
            "created_at": th.get("time") or now,
            "is_reply": False,
        })
        try:
            detail = http.get_json(THREAD.format(no=th.get("no")), host="a.4cdn.org")
        except Exception:
            continue
        for p in (detail.get("posts") or [])[1:40]:
            text = p.get("com") or ""
            if needle not in text.upper() and cash not in text.upper() and needle not in (th.get("sub") or "").upper():
                continue
            posts.append({
                "text": text, "author": p.get("id") or str(p.get("no")),
                "created_at": p.get("time") or now, "is_reply": True,
            })
    if not posts:
        return missing("fourchan", "sentiment", symbol, error="no /biz/ mentions", observed_at=now)
    flags = bot_shill_flags(posts, now)
    shill = shill_ratio(flags)
    sent = sum(lexicon_score(p["text"]) for p in posts) / len(posts)
    vel_z = zscore(len(posts), history or [])
    score = clip(sent * (1.0 - 0.5 * shill))
    authors = len({p["author"] for p in posts})
    conf = max(0.05, min(0.8, 0.15 + 0.03 * authors - 0.3 * shill))
    features = {
        "mention_count": len(posts), "unique_authors": authors, "threads": len(hits),
        "mention_velocity_z": vel_z, "shill_ratio": shill, "bot_flags": flags,
    }
    return present("fourchan", "sentiment", symbol, score, now, confidence=conf, features=features)

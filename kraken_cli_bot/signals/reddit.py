"""Reddit OAuth search. Official API only. Enabled when client id and secret exist."""
import time
import urllib.parse

from signals.config import REDDIT_SUBS, UA, env, redact
from signals.models import clip, missing, present
from signals.textfeat import bot_shill_flags, lexicon_score, shill_ratio, zscore

TOKEN = "https://www.reddit.com/api/v1/access_token"
SEARCH = "https://oauth.reddit.com/r/{sub}/search"


def enabled():
    return bool(env("REDDIT_CLIENT_ID") and env("REDDIT_CLIENT_SECRET"))


def _token(http):
    import base64
    raw = f"{env('REDDIT_CLIENT_ID')}:{env('REDDIT_CLIENT_SECRET')}".encode()
    headers = {
        "Authorization": "Basic " + base64.b64encode(raw).decode(),
        "User-Agent": env("REDDIT_USER_AGENT") or UA,
    }
    form = {"grant_type": "client_credentials"}
    if env("REDDIT_USERNAME") and env("REDDIT_PASSWORD"):
        form = {"grant_type": "password", "username": env("REDDIT_USERNAME"), "password": env("REDDIT_PASSWORD")}
    out = http.post_form(TOKEN, form, headers=headers, host="www.reddit.com")
    tok = out.get("access_token")
    if not tok:
        raise RuntimeError("reddit token missing")
    return tok


def collect(symbol, http, now=None, history=None, subs=None):
    now = time.time() if now is None else now
    if not enabled():
        return missing("reddit", "sentiment", symbol, error="Reddit OAuth credentials not set", enabled=False)
    try:
        token = _token(http)
    except Exception as e:
        return missing("reddit", "sentiment", symbol, error=redact(e), observed_at=now)
    headers = {"Authorization": "Bearer " + token, "User-Agent": env("REDDIT_USER_AGENT") or UA}
    posts = []
    errors = []
    for sub in (subs or REDDIT_SUBS):
        q = urllib.parse.urlencode({"q": f"{symbol} OR ${symbol}", "restrict_sr": "1", "sort": "new", "limit": "25", "t": "day"})
        url = SEARCH.format(sub=sub) + "?" + q
        try:
            payload = http.get_json(url, headers=headers, host="oauth.reddit.com")
        except Exception as e:
            errors.append(redact(e))
            continue
        for child in ((payload.get("data") or {}).get("children") or []):
            d = child.get("data") or {}
            created = d.get("created_utc")
            text = " ".join(x for x in (d.get("title"), d.get("selftext")) if x)
            posts.append({
                "text": text, "author": d.get("author"), "created_at": created or now,
                "account_created": None, "followers": d.get("score") or 0,
                "is_reply": False, "sub": sub, "score": d.get("score") or 0,
                "comments": d.get("num_comments") or 0,
            })
    if not posts:
        return missing("reddit", "sentiment", symbol, error="; ".join(errors) or "no matching posts", observed_at=now)
    flags = bot_shill_flags(posts, now)
    shill = shill_ratio(flags)
    sent = sum(lexicon_score(p["text"]) for p in posts) / len(posts)
    authors = len({p["author"] for p in posts if p.get("author")})
    vel_z = zscore(len(posts), history or [])
    score = clip(sent * (1.0 - 0.5 * shill))
    conf = max(0.05, min(1.0, 0.2 + 0.04 * authors - 0.3 * shill))
    features = {
        "mention_count": len(posts), "unique_authors": authors, "mention_velocity_z": vel_z,
        "shill_ratio": shill, "bot_flags": flags, "subs": list(subs or REDDIT_SUBS),
        "partial_errors": errors,
    }
    return present("reddit", "sentiment", symbol, score, now, confidence=conf, features=features)

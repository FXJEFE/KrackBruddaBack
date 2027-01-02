"""X (Twitter) API v2 recent search. Enabled only when X_BEARER_TOKEN is set."""
import time
import urllib.parse

from signals.config import env, env_int, redact
from signals.models import clip, missing, present
from signals.textfeat import (
    author_quality, bot_shill_flags, engagement_ratio, lexicon_score, shill_ratio, zscore,
)

SEARCH = "https://api.twitter.com/2/tweets/search/recent"


def enabled():
    return bool(env("X_BEARER_TOKEN"))


def _parse_time(raw):
    if not raw:
        return None
    try:
        # 2024-01-02T03:04:05.000Z
        from datetime import datetime, timezone
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return None


def collect(symbol, http, now=None, history=None, kol=None, budget_left=None):
    now = time.time() if now is None else now
    if not enabled():
        return missing("x", "sentiment", symbol, error="X_BEARER_TOKEN not set", enabled=False)
    terms = [f"${symbol}", symbol]
    query = "(" + " OR ".join(terms) + ") -is:retweet"
    params = {
        "query": query,
        "max_results": str(min(100, env_int("SIGNALS_X_MAX_RESULTS", 50))),
        "tweet.fields": "created_at,public_metrics,author_id,in_reply_to_user_id,conversation_id",
        "expansions": "author_id",
        "user.fields": "created_at,public_metrics,verified,username",
    }
    url = SEARCH + "?" + urllib.parse.urlencode(params)
    headers = {"Authorization": "Bearer " + env("X_BEARER_TOKEN")}
    try:
        payload = http.get_json(url, headers=headers, host="api.twitter.com")
    except Exception as e:
        return missing("x", "sentiment", symbol, error=redact(e), observed_at=now)
    tweets = payload.get("data") or []
    users = {u.get("id"): u for u in ((payload.get("includes") or {}).get("users") or [])}
    if not tweets:
        return missing("x", "sentiment", symbol, error="no recent posts", observed_at=now)
    posts = []
    weighted = 0.0
    weight_sum = 0.0
    kol_hits = 0
    kol = {k.lower() for k in (kol or [])}
    eng_vals = []
    for tw in tweets:
        user = users.get(tw.get("author_id")) or {}
        metrics = tw.get("public_metrics") or {}
        um = user.get("public_metrics") or {}
        created = _parse_time(tw.get("created_at")) or now
        acct = _parse_time(user.get("created_at"))
        followers = um.get("followers_count") or 0
        age_days = ((now - acct) / 86400.0) if acct else 0
        verified = bool(user.get("verified"))
        q = author_quality(followers, age_days, verified)
        text = tw.get("text") or ""
        sent = lexicon_score(text)
        weighted += sent * q
        weight_sum += q
        likes = metrics.get("like_count") or 0
        replies = metrics.get("reply_count") or 0
        reposts = metrics.get("retweet_count") or 0
        eng_vals.append(engagement_ratio(likes, replies, reposts, followers))
        uname = (user.get("username") or "").lower()
        if uname and uname in kol:
            kol_hits += 1
        posts.append({
            "text": text, "author": tw.get("author_id"), "created_at": created,
            "account_created": acct, "followers": followers,
            "is_reply": bool(tw.get("in_reply_to_user_id")),
        })
    flags = bot_shill_flags(posts, now)
    shill = shill_ratio(flags)
    authors = len({p["author"] for p in posts})
    velocity = len(posts)
    vel_z = zscore(velocity, history or [])
    sent = (weighted / weight_sum) if weight_sum else 0.0
    # High shill pressure pulls the score toward zero and lowers confidence.
    score = clip(sent * (1.0 - 0.6 * shill) + 0.15 * (1 if kol_hits else 0) * (1 if sent >= 0 else -1))
    conf = max(0.05, min(1.0, 0.25 + 0.05 * authors + 0.1 * min(len(posts), 20) / 20.0 - 0.4 * shill))
    features = {
        "mention_count": len(posts),
        "unique_authors": authors,
        "mention_velocity": velocity,
        "mention_velocity_z": vel_z,
        "engagement_ratio": (sum(eng_vals) / len(eng_vals)) if eng_vals else None,
        "kol_hits": kol_hits,
        "shill_ratio": shill,
        "bot_flags": flags,
        "lexicon": sent,
    }
    return present("x", "sentiment", symbol, score, now, confidence=conf, features=features)

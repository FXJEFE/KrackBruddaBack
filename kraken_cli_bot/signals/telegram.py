"""Public Telegram channels via Bot API when credentials exist. Otherwise a stub."""
import time
import urllib.parse

from signals.config import env, redact
from signals.models import clip, missing, present
from signals.textfeat import lexicon_score, zscore

API = "https://api.telegram.org/bot{token}/{method}"


def enabled():
    return bool(env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHANNEL_IDS"))


def collect(symbol, http, now=None, history=None):
    now = time.time() if now is None else now
    if not env("TELEGRAM_BOT_TOKEN"):
        return missing("telegram", "sentiment", symbol, error="TELEGRAM_BOT_TOKEN not set; stubbed", enabled=False)
    channels = [c.strip() for c in env("TELEGRAM_CHANNEL_IDS").split(",") if c.strip()]
    if not channels:
        return missing("telegram", "sentiment", symbol, error="TELEGRAM_CHANNEL_IDS not set; stubbed", enabled=False)
    token = env("TELEGRAM_BOT_TOKEN")
    posts = []
    errors = []
    # getUpdates only sees channels the bot is already in. No login-wall scrape.
    url = API.format(token=token, method="getUpdates") + "?" + urllib.parse.urlencode({"limit": 100, "timeout": 0})
    try:
        payload = http.get_json(url, host="api.telegram.org")
    except Exception as e:
        return missing("telegram", "sentiment", symbol, error=redact(e), observed_at=now)
    if not payload.get("ok"):
        return missing("telegram", "sentiment", symbol, error="telegram getUpdates failed", observed_at=now)
    wanted = {c.lstrip("@").lower() for c in channels}
    needle = symbol.upper()
    for upd in payload.get("result") or []:
        msg = upd.get("channel_post") or upd.get("message") or {}
        chat = msg.get("chat") or {}
        uname = (chat.get("username") or "").lower()
        cid = str(chat.get("id") or "")
        if wanted and uname not in wanted and cid not in wanted and ("@" + uname) not in wanted:
            continue
        text = msg.get("text") or msg.get("caption") or ""
        if needle not in text.upper() and ("$" + needle) not in text.upper():
            continue
        posts.append({"text": text, "created_at": msg.get("date") or now, "author": uname or cid})
    if not posts:
        return missing("telegram", "sentiment", symbol, error="; ".join(errors) or "no channel posts for symbol", observed_at=now)
    sent = sum(lexicon_score(p["text"]) for p in posts) / len(posts)
    vel_z = zscore(len(posts), history or [])
    features = {"mention_count": len(posts), "unique_authors": len({p["author"] for p in posts}), "mention_velocity_z": vel_z}
    return present("telegram", "sentiment", symbol, clip(sent), now, confidence=0.4, features=features)

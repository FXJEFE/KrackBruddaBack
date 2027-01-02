"""Lexicon sentiment, emoji cues, and bot/shill heuristics."""
import math
import re
from collections import Counter

POS = {
    "moon": 1.2, "mooning": 1.3, "bull": 0.8, "bullish": 1.1, "pump": 0.7, "pumping": 0.9,
    "breakout": 0.8, "gem": 0.7, "undervalued": 0.6, "accumulate": 0.6, "buy": 0.5,
    "long": 0.4, "ath": 0.7, "send": 0.5, "sending": 0.6, "rocket": 0.8, "based": 0.4,
    "strong": 0.4, "hold": 0.3, "hodl": 0.4, "green": 0.3, "rip": 0.2, "love": 0.3,
}
NEG = {
    "dump": -1.1, "dumping": -1.2, "rug": -1.4, "rugged": -1.5, "scam": -1.4, "bear": -0.8,
    "bearish": -1.1, "sell": -0.6, "short": -0.5, "dead": -1.0, "rekt": -1.0, "honeypot": -1.5,
    "jeet": -0.7, "exit": -0.4, "bleed": -0.8, "crash": -1.0, "fade": -0.5, "overvalued": -0.6,
    "hack": -1.2, "exploit": -1.1, "unlock": -0.4, "dilution": -0.6,
}
EMOJI = {
    "🚀": 0.8, "🌕": 0.6, "💎": 0.4, "🙌": 0.3, "🔥": 0.4, "📈": 0.6, "🟢": 0.3,
    "💀": -0.6, "📉": -0.7, "🔻": -0.5, "🩸": -0.6, "🚨": -0.4, "🤡": -0.4, "🧻": -0.3,
}
WORD = re.compile(r"[A-Za-z']+")
MODEL_HOOK = None  # optional callable(text) -> float in [-1, 1]


def set_model_hook(fn):
    global MODEL_HOOK
    MODEL_HOOK = fn


def lexicon_score(text):
    if not text:
        return 0.0
    raw = str(text)
    score = 0.0
    n = 0
    for w in WORD.findall(raw.lower()):
        if w in POS:
            score += POS[w]; n += 1
        elif w in NEG:
            score += NEG[w]; n += 1
    for ch, val in EMOJI.items():
        c = raw.count(ch)
        if c:
            score += val * c; n += c
    if MODEL_HOOK:
        try:
            hook = float(MODEL_HOOK(raw))
            score = 0.5 * score / max(n, 1) + 0.5 * hook
            return max(-1.0, min(1.0, score))
        except Exception:
            pass
    if n == 0:
        return 0.0
    return max(-1.0, min(1.0, math.tanh(score / max(n, 1))))


def normalize_text(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def bot_shill_flags(posts, now, new_account_days=30, burst_window=120, burst_n=4):
    """posts: iterable of dicts with text, author, created_at, followers, is_reply."""
    posts = list(posts)
    flags = {
        "duplicate_text": 0, "new_accounts": 0, "burst_posting": 0, "reply_spam": 0,
        "authors": 0, "posts": len(posts),
    }
    if not posts:
        return flags
    texts = Counter(normalize_text(p.get("text")) for p in posts if p.get("text"))
    flags["duplicate_text"] = sum(c for t, c in texts.items() if t and c >= 3)
    authors = {}
    for p in posts:
        authors.setdefault(p.get("author") or "?", []).append(p)
    flags["authors"] = len(authors)
    for author, rows in authors.items():
        created = [r.get("account_created") for r in rows if r.get("account_created")]
        if created:
            age_days = (now - min(created)) / 86400.0
            if age_days < new_account_days:
                flags["new_accounts"] += 1
        times = sorted(r.get("created_at") or 0 for r in rows)
        burst = 1
        best = 1
        for i in range(1, len(times)):
            if times[i] - times[i - 1] <= burst_window:
                burst += 1
                best = max(best, burst)
            else:
                burst = 1
        if best >= burst_n:
            flags["burst_posting"] += 1
        replies = sum(1 for r in rows if r.get("is_reply"))
        if len(rows) >= 3 and replies / len(rows) >= 0.7:
            flags["reply_spam"] += 1
    return flags


def shill_ratio(flags):
    posts = max(flags.get("posts") or 0, 1)
    authors = max(flags.get("authors") or 0, 1)
    dup = (flags.get("duplicate_text") or 0) / posts
    neu = (flags.get("new_accounts") or 0) / authors
    burst = (flags.get("burst_posting") or 0) / authors
    reply = (flags.get("reply_spam") or 0) / authors
    return max(0.0, min(1.0, 0.35 * dup + 0.25 * neu + 0.25 * burst + 0.15 * reply))


def author_quality(followers=0, account_age_days=0, verified=False):
    f = math.log10(max(float(followers or 0), 1.0) + 1.0) / 6.0
    a = min(max(float(account_age_days or 0), 0.0) / 365.0, 1.0)
    v = 0.25 if verified else 0.0
    return max(0.05, min(1.5, 0.45 * f + 0.30 * a + v + 0.15))


def engagement_ratio(likes=0, replies=0, reposts=0, followers=0):
    eng = float(likes or 0) + 2.0 * float(replies or 0) + 1.5 * float(reposts or 0)
    return eng / max(float(followers or 0), 1.0)


def zscore(value, history):
    hist = [float(x) for x in history if x is not None]
    if value is None or len(hist) < 3:
        return None
    mu = sum(hist) / len(hist)
    var = sum((x - mu) ** 2 for x in hist) / len(hist)
    sd = math.sqrt(var)
    if sd <= 1e-12:
        return 0.0
    return (float(value) - mu) / sd

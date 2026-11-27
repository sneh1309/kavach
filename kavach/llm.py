"""Claude is used ONLY to read news headlines -> sentiment score. Token-saving rules:

* only called for symbols that already passed the technical filter
* headlines are hashed; identical headline sets are answered from a 12h local cache
* hard daily call cap (llm.max_calls_per_day), low effort, short structured JSON output
* no account data, balances or positions are ever sent - only ticker + public headlines
* if no API key / cap reached -> free keyword fallback, trading still works
"""
from __future__ import annotations

import hashlib
import json

from . import journal
from .config import DATA_DIR, get_secret, settings

MODEL_STATE = DATA_DIR / "model_state.json"

SYSTEM = (
    "You are a financial news analyst. Rate how the given headlines are likely to affect the "
    "stock price over the next 1-10 trading days. Ignore hype; weigh earnings, guidance, "
    "regulation, lawsuits, M&A, analyst actions and macro events. If headlines are stale, "
    "mixed or irrelevant, return a score near 0 with low confidence."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "number", "description": "-1 very bearish .. +1 very bullish"},
        "confidence": {"type": "number", "description": "0..1"},
        "risk_events": {"type": "array", "items": {"type": "string"},
                        "description": "upcoming events that add risk, e.g. earnings date, FDA ruling"},
        "summary": {"type": "string", "description": "one sentence"},
    },
    "required": ["score", "confidence", "risk_events", "summary"],
    "additionalProperties": False,
}

POS = ("beat", "beats", "upgrade", "raises", "record", "surge", "approval", "approved", "buyback",
       "partnership", "strong", "outperform", "growth", "wins", "expands")
NEG = ("miss", "misses", "downgrade", "cuts", "lawsuit", "probe", "investigation", "recall", "plunge",
       "falls", "weak", "layoffs", "fraud", "delay", "warning", "sec charges", "bankrupt")


def current_model() -> str:
    if MODEL_STATE.exists():
        try:
            return json.loads(MODEL_STATE.read_text())["model"]
        except Exception:
            pass
    return settings()["llm"]["model"]


def keyword_sentiment(news: list[dict]) -> dict:
    score = 0
    for n in news:
        t = (n["headline"] + " " + n["summary"]).lower()
        score += sum(w in t for w in POS) - sum(w in t for w in NEG)
    s = max(-1.0, min(1.0, score / max(len(news), 1) / 2))
    return {"score": s, "confidence": 0.3 if news else 0.0, "risk_events": [],
            "summary": "keyword fallback (no LLM)", "source": "keywords"}


def news_sentiment(symbol: str, news: list[dict]) -> dict:
    cfg = settings()["llm"]
    if not news:
        return {"score": 0.0, "confidence": 0.0, "risk_events": [], "summary": "no recent news",
                "source": "none"}
    news = news[: cfg["max_headlines_per_symbol"]]
    key = hashlib.sha256((symbol + "|".join(sorted(n["id"] for n in news))).encode()).hexdigest()
    if (hit := journal.cache_get(key, max_age_hours=12)) is not None:
        return hit | {"source": "cache"}

    if not cfg.get("enabled") or not get_secret("ANTHROPIC_API_KEY") \
            or journal.llm_calls_today() >= cfg["max_calls_per_day"]:
        return keyword_sentiment(news)

    import anthropic
    client = anthropic.Anthropic(api_key=get_secret("ANTHROPIC_API_KEY"), max_retries=2, timeout=60)
    lines = "\n".join(f"- [{n['created_at'][:10]}] {n['headline']} :: {n['summary']}" for n in news)
    model = current_model()
    kwargs = dict(
        model=model,
        max_tokens=2000,
        system=SYSTEM,
        output_config={"effort": cfg.get("effort", "low"),
                       "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": f"Ticker: {symbol}\nHeadlines:\n{lines}"}],
    )
    try:
        try:  # server-side fallback if the model declines (supported on current Opus/Sonnet/Fable)
            resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                               fallbacks="default", **kwargs)
        except anthropic.BadRequestError:
            resp = client.messages.create(**kwargs)  # model without fallback support (e.g. Haiku)
    except anthropic.APIError:
        return keyword_sentiment(news)

    journal.record_llm_usage(resp.usage.input_tokens, resp.usage.output_tokens)
    if resp.stop_reason in ("refusal", "max_tokens"):
        return keyword_sentiment(news)
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        out = json.loads(text)
        out["score"] = max(-1.0, min(1.0, float(out["score"])))
        out["confidence"] = max(0.0, min(1.0, float(out["confidence"])))
    except (ValueError, KeyError, TypeError):
        return keyword_sentiment(news)
    out["source"] = model
    journal.cache_put(key, out)
    return out


def update_model() -> str:
    """Pick the newest model in the configured family via the Models API and save it.

    This is how the agent's LLM stays current: run weekly (scripts/install_tasks.ps1 does it).
    """
    import datetime as dt

    import anthropic
    family = settings()["llm"]["family"]
    client = anthropic.Anthropic(api_key=get_secret("ANTHROPIC_API_KEY"))
    models = [m for m in client.models.list() if m.id.startswith(family)]
    if not models:
        return f"no models found for family {family}; keeping {current_model()}"
    newest = max(models, key=lambda m: m.created_at)
    old = current_model()
    MODEL_STATE.write_text(json.dumps({"model": newest.id, "checked": dt.datetime.now().isoformat()}))
    return f"model: {old} -> {newest.id}" if newest.id != old else f"already on newest: {old}"

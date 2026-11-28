"""Request attribution and pricing for model calls, without storing prompts."""
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
import os
from uuid import uuid4

_context = ContextVar("softline_model_context", default={})


@contextmanager
def model_context(*, conversation_id=None, channel=None, purpose=None):
    previous = _context.get()
    info = dict(previous)
    if conversation_id is not None:
        info.update(conversation_id=conversation_id, request_id=uuid4().hex, channel=channel)
    if purpose is not None:
        info["purpose"] = purpose
    token = _context.set(info)
    try:
        yield
    finally:
        _context.reset(token)


def model_call(model, purpose, *args, **kwargs):
    with model_context(purpose=purpose):
        return model.complete(*args, **kwargs)


def measurement(model, usage, duration_ms, error):
    record = {"model": model, "duration_ms": duration_ms, "error": error,
              "purpose": "dialogue", **_context.get()}
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(field)
        record[field] = value if type(value) is int and value >= 0 else None
    record.update(cost=None, currency=None, cost_status="tariff_unconfigured")
    if record["prompt_tokens"] is None or record["completion_tokens"] is None:
        record["cost_status"] = "usage_unavailable"
        return record
    currency = os.getenv("SOFTLINE_LLM_TARIFF_CURRENCY")
    if not currency or os.getenv("SOFTLINE_LLM_TARIFF_MODEL") != model:
        return record
    try:
        tariffs = [Decimal(os.environ[key]) for key in (
            "SOFTLINE_LLM_INPUT_PER_MILLION", "SOFTLINE_LLM_OUTPUT_PER_MILLION")]
        if not all(value.is_finite() and value >= 0 for value in tariffs):
            return record
        total = (record["prompt_tokens"] * tariffs[0] + record["completion_tokens"] * tariffs[1]) / 1_000_000
    except (InvalidOperation, KeyError):
        return record
    record.update(cost=str(total), currency=currency, cost_status="calculated")
    return record

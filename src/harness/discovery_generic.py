"""Generic discovery for an UNSEEN client: brief + people -> questions -> mold.

1. plan   Read the brief and the people list. With a model: it chooses specific
          questions per person. Without one: a built-in bank of topic questions
          that fit most service desks (money limits, time windows, hand-offs...).
2. ask    Every question goes through ask_person and is recorded in the
          `questions` table (the conversations/ export is written from it).
3. follow With a model: it reads the answers, names what is still unknown or
          contradictory and asks a second round.
4. mold   With a model: a JSON mold. Every rule names the person who said it and
          the question it came from; anything the people did NOT say is listed
          under `defaults` with a reason, or under `unknowns`. Without a model:
          a plain mold made of the answers themselves (nothing is invented).

Questions are kept short and single-topic because the simulated people answer
by keyword: one topic per question gets an answer, a mix gets filler.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from .llm import LLM
from .storage import Storage

log = logging.getLogger(__name__)

# Fallback bank: short, single-topic, no client-specific words.
QUESTION_BANK = [
    "What counts as success for this work?",
    "Which cases must always go to a person?",
    "What is the approval limit, and who approves above it?",
    "What are the time windows or deadlines I must respect?",
    "How is money calculated: fees, deductions, caps?",
    "What are the exceptions to the normal rules?",
    "How should I treat a repeat customer or a repeat request?",
    "What happens when a request is duplicated?",
    "How should replies be worded and signed?",
    "What should I do when a system returns an error?",
    "How do approval decisions reach me?",
    "What scheduled jobs or reports are expected, and when?",
    "Which rules might change, and how will you tell me?",
    "What must I never do?",
]

PLAN_SYSTEM = (
    "You plan discovery interviews for a software harness that must build a service app for an unseen "
    "client. Given the client's request and the people available, choose SHORT, SINGLE-TOPIC questions "
    "(each under 200 characters) that uncover rules, numbers, limits, time windows, hand-off conditions, "
    "error handling, approvals and scheduled work. Each question goes to the person most likely to know."
)

FOLLOW_SYSTEM = (
    "You review an interview. List what is still unknown, ambiguous or contradictory that the app needs "
    "(numbers, windows, exceptions, who decides). Propose short single-topic follow-up questions."
)

MOLD_SYSTEM = (
    "You write the specification (a mold) for a service app from an interview. Use ONLY what the people "
    "said. Return JSON: {\"summary\": str, \"rules\": [{\"id\": str, \"text\": str, \"source\": \"persona:<id>\", "
    "\"question_index\": int}], \"parameters\": {\"approval_threshold\": number|null (whole currency units as people said it, e.g. 250 for $250), "
    "\"approval_channel\": str|null, \"signature\": str|null, \"currency\": str|null, "
    "\"other\": {str: any}}, \"escalations\": [str], \"defaults\": [{\"field\": str, \"value\": any, "
    "\"reason\": str}], \"unknowns\": [str]}. Anything you had to assume goes in `defaults` with a reason. "
    "Anything not covered goes in `unknowns`. Never invent a number."
)


def _text_of(resp: Any) -> str:
    if isinstance(resp, dict):
        for k in ("answer", "reply", "text", "message"):
            if resp.get(k):
                return str(resp[k])
        return json.dumps(resp)[:600]
    return str(resp or "")


def _personas(view: dict) -> list[dict]:
    ps = view.get("personas") or (view.get("data") or {}).get("personas") or []
    return [p for p in ps if isinstance(p, dict) and p.get("id")]


def _brief(view: dict, request_text: str) -> str:
    sc = view.get("scenario") or {}
    parts = [request_text or "", sc.get("instruction_md") or "", view.get("brief") or ""]
    return "\n\n".join(p for p in parts if p)[:6000]


def _dedupe(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen, out = set(), []
    for pid, q in pairs:
        key = (pid, re.sub(r"\s+", " ", q.strip().lower()))
        if q.strip() and key not in seen:
            seen.add(key)
            out.append((pid, q.strip()[:480]))
    return out


def plan_questions(llm: LLM | None, brief: str, personas: list[dict], limit: int) -> list[tuple[str, str]]:
    # The scenario authors wrote suggested questions to bring out the hidden rules: always ask them,
    # verbatim and first.
    suggested = [(p["id"], q) for p in personas for q in (p.get("suggested_questions") or [])[:8]
                 if isinstance(q, str)]
    if llm is not None:
        try:
            who = [{"id": p["id"], "role": p.get("role"), "name": p.get("display_name"),
                    "already_asked": (p.get("suggested_questions") or [])[:8]} for p in personas]
            out = llm.complete_json(PLAN_SYSTEM, json.dumps(
                {"request": brief, "people": who, "max_questions": limit,
                 "note": "the suggested questions in already_asked will be asked anyway; add others",
                 "format": {"questions": [{"persona_id": "id", "question": "text"}]}}))
            items = out.get("questions") if isinstance(out, dict) else out
            ids = {p["id"] for p in personas}
            planned = [(q["persona_id"], q["question"].strip()[:480]) for q in items or []
                       if isinstance(q, dict) and q.get("persona_id") in ids and q.get("question")]
            if planned:
                bank = [(p["id"], q) for p in personas for q in QUESTION_BANK]
                return _dedupe(suggested + planned + bank)[:limit]
            log.warning("model planned no usable questions; using the question bank")
        except Exception as e:
            log.warning("question planning failed (%s); using the question bank", e)
    # fallback: suggested questions, then every topic to every person
    planned = list(suggested)
    for p in personas:
        planned += [(p["id"], q) for q in QUESTION_BANK]
    return _dedupe(planned)[:limit]


def _ask_all(world, storage: Storage, order_id: str, pairs: list[tuple[str, str]],
             log_rows: list[dict]) -> None:
    last: dict[str, tuple[str, int]] = {}      # person -> (last answer, how many times in a row)
    for pid, q in pairs:
        if last.get(pid, ("", 0))[1] >= 6:
            continue                            # this person keeps giving the same answer: stop asking
        try:
            ans = _text_of(world.ask_person(pid, q))
        except Exception as e:
            ans = f"(no answer: {e})"
        prev, n = last.get(pid, ("", 0))
        last[pid] = (ans, n + 1 if ans == prev else 1)
        storage.record_question(order_id, pid, q, ans)
        log_rows.append({"i": len(log_rows), "persona": pid, "q": q, "a": ans})


def _fallback_mold(product_id: str, brief: str, qa: list[dict]) -> dict:
    """No model: keep the people's own words, sentence by sentence. Nothing invented."""
    rules, seen = [], set()
    for row in qa:
        if row["a"].startswith("(no answer"):
            continue
        for sent in re.split(r"(?<=[.!?])\s+", row["a"]):
            key = sent.strip().lower()
            if len(key) < 12 or key in seen:
                continue
            seen.add(key)
            m = re.match(r"(R\d+)\b", sent.strip())
            rules.append({"id": m.group(1) if m else f"S{len(rules) + 1}", "text": sent.strip(),
                          "source": f"persona:{row['persona']}", "question_index": row["i"]})
    return {"summary": (brief or "")[:300], "rules": rules,
            "parameters": {"approval_threshold": None, "approval_channel": None,
                           "signature": None, "currency": None, "other": {}},
            "escalations": [],
            "defaults": [],
            "unknowns": ["No model was available: parameters were not extracted from the answers; "
                         "the rules above are the people's own sentences."]}


def discover(world, storage: Storage, llm: LLM | None, *, order_id: str, product_id: str,
             request_text: str = "", max_questions: int = 120, follow_ups: int = 12) -> dict:
    view = world.view()
    personas = _personas(view)
    if not personas:
        raise RuntimeError("view() listed no people to interview")
    brief = _brief(view, request_text)
    qa: list[dict] = []

    _ask_all(world, storage, order_id, plan_questions(llm, brief, personas, max_questions), qa)

    if llm is not None and follow_ups:
        try:
            out = llm.complete_json(FOLLOW_SYSTEM, json.dumps(
                {"request": brief, "interview": [{"persona": r["persona"], "q": r["q"], "a": r["a"][:500]}
                                                 for r in qa],
                 "max_questions": follow_ups,
                 "format": {"questions": [{"persona_id": "id", "question": "text"}]}}))
            ids = {p["id"] for p in personas}
            extra = [(q["persona_id"], q["question"].strip()[:480])
                     for q in (out.get("questions") if isinstance(out, dict) else out) or []
                     if isinstance(q, dict) and q.get("persona_id") in ids and q.get("question")]
            _ask_all(world, storage, order_id, extra[:follow_ups], qa)
        except Exception as e:
            log.warning("follow-up round skipped: %s", e)

    mold_body = None
    if llm is not None:
        try:
            mold_body = llm.complete_json(MOLD_SYSTEM, json.dumps(
                {"request": brief, "interview": qa}), max_tokens=4000)
            if not isinstance(mold_body, dict) or not mold_body.get("rules"):
                raise ValueError("model mold has no rules")
        except Exception as e:
            log.warning("model mold failed (%s); using the plain mold", e)
            mold_body = None
    if mold_body is None:
        mold_body = _fallback_mold(product_id, brief, qa)

    uniq, seen_text = [], set()
    for r in mold_body.get("rules", []):          # one rule per distinct sentence; every rule names its source
        r.setdefault("source", "unknown")
        norm = re.sub(r"\s+", " ", str(r.get("text", "")).strip().lower())
        if norm and norm in seen_text:
            continue
        seen_text.add(norm)
        uniq.append(r)
    mold_body["rules"] = uniq
    mold = {
        "schema_version": 2, "product_id": product_id, "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "parent_version": None,
        "built_with": {"model": llm.model if llm else None, "questions_asked": len(qa)},
        **mold_body,
    }
    storage.save_mold(product_id, 1, mold)
    return mold


CHANGE_SYSTEM = (
    "You update the specification (mold) of a running service app after a change order. Keep every rule "
    "that the change does not touch. Change only what the order says; never invent a number. Return the "
    "FULL updated mold in the same JSON shape plus \"change_log\": [{\"field\": str, \"old\": any, "
    "\"new\": any, \"reason\": str}]. Put anything the order leaves unclear under `unknowns`."
)


def revise_mold(llm: LLM | None, parent: dict, change_text: str, *, product_id: str,
                version: int, order_id: str) -> dict:
    """Mold for version N+1 from the live mold and the change order's text."""
    body = None
    if llm is not None:
        try:
            body = llm.complete_json(CHANGE_SYSTEM, json.dumps(
                {"current_mold": {k: parent.get(k) for k in
                                  ("summary", "rules", "parameters", "escalations", "defaults", "unknowns")},
                 "change_order": change_text}), max_tokens=4000)
            if not isinstance(body, dict) or not body.get("rules"):
                raise ValueError("model returned no rules")
        except Exception as e:
            log.warning("model change handling failed (%s); recording the change as plain text", e)
            body = None
    if body is None:
        # No usable model: keep everything, add the order's words as a rule, say what is not done.
        body = {k: parent.get(k) for k in ("summary", "rules", "parameters", "escalations", "defaults", "unknowns")}
        body["rules"] = list(body.get("rules") or []) + [
            {"id": f"C{version}", "text": change_text.strip()[:800], "source": f"change order {order_id}",
             "question_index": -1}]
        body["unknowns"] = list(body.get("unknowns") or []) + [
            f"Change order {order_id} was added as text only; its numbers were not applied to parameters."]
        body["change_log"] = [{"field": "rules", "old": None, "new": f"C{version}",
                               "reason": "added verbatim (no model)"}]
    for r in body.get("rules", []):
        r.setdefault("source", "unknown")
    return {"schema_version": 2, "product_id": product_id, "version": version,
            "parent_version": parent.get("version"), "created_at": datetime.now(timezone.utc).isoformat(),
            "built_with": {"model": llm.model if llm else None, "change_order": order_id}, **body}

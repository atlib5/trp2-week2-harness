"""Generic discovery (unseen client) and the model client, with scripted fakes."""
import json

import httpx
import pytest

from harness.db import init_db, open_db
from harness.discovery_generic import QUESTION_BANK, discover
from harness.llm import LLM, LLMConfig, LLMError, config_from, parse_json
from harness.storage import Storage


class World:
    def __init__(self, personas):
        self.personas, self.asked = personas, []

    def view(self):
        return {"scenario": {"instruction_md": "Run a pantry subscription desk."}, "personas": self.personas}

    def ask_person(self, pid, q):
        self.asked.append((pid, q))
        return {"answer": f"{pid} says (#{len(self.asked)}): approvals above $300 go to #approvals. Boxes ship Tuesday."}


class FakeLLM:
    model = "fake-model"

    def __init__(self, mold=None, plan=None, follow=None):
        self.mold, self.plan, self.follow, self.calls = mold, plan, follow, []

    def complete_json(self, system, user, **kw):
        self.calls.append(system[:20])
        if system.startswith("You plan"):
            return self.plan
        if system.startswith("You review"):
            return self.follow
        return self.mold


def store(tmp_path):
    c = open_db(tmp_path / "d.db"); init_db(c)
    return Storage(c)


PEOPLE = [{"id": "ana", "role": "owner", "suggested_questions": []},
          {"id": "bo", "role": "ops", "suggested_questions": ["Who packs the boxes?"]}]


def test_without_a_model_uses_question_bank_and_invents_nothing(tmp_path):
    st, w = store(tmp_path), World(PEOPLE)
    mold = discover(w, st, None, order_id="O1", product_id="p", max_questions=100)
    assert len(w.asked) == len(PEOPLE) * len(QUESTION_BANK) + 1      # + bo's suggested question
    assert len(st.get_questions("O1")) == len(w.asked)               # every Q&A is recorded
    assert mold["built_with"]["model"] is None
    assert mold["parameters"]["approval_threshold"] is None          # not guessed
    assert mold["unknowns"] and all(r["source"].startswith("persona:") for r in mold["rules"])
    assert st.get_mold("p", 1)["product_id"] == "p"


def test_with_a_model_plans_follows_up_and_marks_defaults(tmp_path):
    st, w = store(tmp_path), World(PEOPLE)
    llm = FakeLLM(
        plan={"questions": [{"persona_id": "ana", "question": "What is the approval limit?"},
                            {"persona_id": "ghost", "question": "dropped: unknown person"}]},
        follow={"questions": [{"persona_id": "bo", "question": "When do boxes ship?"}]},
        mold={"summary": "pantry desk", "rules": [{"id": "R1", "text": "Approve above $300",
                                                   "source": "persona:ana", "question_index": 0},
                                                  {"id": "R2", "text": "Ship Tuesday", "question_index": 1}],
              "parameters": {"approval_threshold_cents": 30000, "approval_channel": "approvals"},
              "defaults": [{"field": "signature", "value": "Team", "reason": "nobody said"}],
              "unknowns": []})
    mold = discover(w, st, llm, order_id="O2", product_id="p2")
    asked = [q for _, q in w.asked]
    assert asked[:2] == ["Who packs the boxes?", "What is the approval limit?"]   # suggested first, then the model's
    assert "What counts as success for this work?" in asked and "When do boxes ship?" in asked   # then the topic list
    assert len(asked) == len(set(w.asked))                                        # no exact repeats
    assert mold["parameters"]["approval_threshold_cents"] == 30000
    assert mold["defaults"][0]["reason"]                              # defaults carry a reason
    assert mold["rules"][1]["source"] == "unknown"                    # a missing source is flagged
    assert mold["built_with"]["model"] == "fake-model" and mold["built_with"]["questions_asked"] > 3


def test_a_failing_model_falls_back_instead_of_breaking_the_build(tmp_path):
    class Broken(FakeLLM):
        def complete_json(self, *a, **k):
            raise LLMError("quota")
    st, w = store(tmp_path), World(PEOPLE[:1])
    mold = discover(w, st, Broken(), order_id="O3", product_id="p3", max_questions=5)
    assert len(w.asked) == 5 and mold["rules"]                         # bank questions, plain mold


def test_no_people_is_a_clear_error(tmp_path):
    with pytest.raises(RuntimeError, match="no people"):
        discover(World([]), store(tmp_path), None, order_id="O4", product_id="p")


# ---------------- model client ----------------

def test_config_priority_gateway_then_sandbox_then_dev():
    gw = {"openai_base_url": "https://gw/v1/", "api_key": "K1", "model": "m1"}
    assert config_from(gw, {}).source == "gateway" and config_from(gw, {}).base_url == "https://gw/v1"
    sb = {"SIMHOURS_MODEL_OPENAI_BASE_URL": "https://sb/v1", "SIMHOURS_MODEL_API_KEY": "K2", "SIMHOURS_MODEL": "m2"}
    assert config_from(None, sb).source == "sandbox"
    dev = {"LLM_API_KEY": "K3", "LLM_MODEL": "m3"}
    c = config_from(None, dev)
    assert c.source == "dev" and "generativelanguage" in c.base_url
    assert config_from(None, {}) is None                               # no model: callers fall back


def test_client_retries_429_then_succeeds_and_counts_tokens():
    seq = iter([httpx.Response(429, headers={"retry-after": "1"}),
                httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}],
                                          "usage": {"prompt_tokens": 7, "completion_tokens": 3}})])
    sleeps = []
    llm = LLM(LLMConfig("https://x/v1", "k", "m", rpm=600), httpx.Client(transport=httpx.MockTransport(lambda r: next(seq))),
              sleep=sleeps.append)
    assert llm.chat([{"role": "user", "content": "yo"}]) == "hi"
    assert (llm.usage.calls, llm.usage.errors, llm.usage.tokens_in, llm.usage.tokens_out) == (1, 1, 7, 3)
    assert 1 in sleeps                                                 # honoured Retry-After


def test_client_spaces_calls_to_the_free_tier_rate():
    ok = httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    sleeps = []
    llm = LLM(LLMConfig("https://x/v1", "k", "m", rpm=6), httpx.Client(transport=httpx.MockTransport(lambda r: ok)),
              sleep=sleeps.append)
    llm.chat([{"role": "user", "content": "1"}]); llm.chat([{"role": "user", "content": "2"}])
    assert any(s > 5 for s in sleeps)                                  # 6/min -> ~10 s apart


def test_parse_json_handles_fences_and_prose():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Sure! {"a": [1, 2]} hope that helps') == {"a": [1, 2]}
    with pytest.raises(ValueError):
        parse_json("no json here")


def test_reasoning_effort_is_sent_only_when_configured(monkeypatch):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    llm = LLM(LLMConfig("https://x/v1", "k", "m", rpm=600), httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    llm.chat([{"role": "user", "content": "a"}])
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")
    llm.chat([{"role": "user", "content": "b"}])
    assert "reasoning_effort" not in seen[0] and seen[1]["reasoning_effort"] == "low"


def test_malformed_rpm_setting_falls_back_instead_of_crashing():
    env = {"LLM_API_KEY": "k", "LLM_MODEL": "m", "LLM_RPM": "4SIMHOURS_RELAY_KEY=secret"}
    cfg = config_from(None, env)
    assert cfg is not None and cfg.rpm == 8.0


def test_identical_rules_are_kept_once_and_a_repeating_person_is_not_pestered(tmp_path):
    class Parrot(World):
        def ask_person(self, pid, q):
            self.asked.append((pid, q))
            return {"answer": "Refund what the customer asks for, up to what they paid."}
    st, w = store(tmp_path), Parrot([{"id": "sam", "role": "owner", "suggested_questions": []}])
    mold = discover(w, st, None, order_id="O9", product_id="p9", max_questions=100)
    assert len(w.asked) == 6                                         # stopped after 6 identical answers in a row
    assert len(mold["rules"]) == 1                                   # one rule, not one per question

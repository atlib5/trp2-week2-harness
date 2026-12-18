"""Generic pipeline: unseen client -> interview -> mold -> deploy -> live -> change order."""
import json

import pytest

from harness import generic_pipeline as gp
from harness.db import init_db, open_db
from harness.generic_pipeline import is_halden, run_change_generic, run_new_product_generic
from harness.storage import Storage


class Script:
    model = "scripted"

    class usage:  # noqa: N801
        tokens_in, tokens_out = 11, 5

    def __init__(self):
        self.change_seen = None

    def complete_json(self, system, user, **kw):
        if system.startswith("You plan"):
            return {"questions": [{"persona_id": "ana", "question": "What is the approval limit?"}]}
        if system.startswith("You review"):
            return {"questions": []}
        if system.startswith("You update"):
            self.change_seen = json.loads(user)
            return {"summary": "s", "rules": [{"id": "R1", "text": "Approve above $150", "source": "persona:ana"}],
                    "parameters": {"approval_threshold_cents": 15000, "approval_channel": "approvals"},
                    "change_log": [{"field": "approval_threshold_cents", "old": 30000, "new": 15000,
                                    "reason": "change order"}]}
        return {"summary": "pantry", "rules": [{"id": "R1", "text": "Approve above $300", "source": "persona:ana"}],
                "parameters": {"approval_threshold_cents": 30000, "approval_channel": "approvals"}}


class World:
    def __init__(self):
        self.done, self.changed = [], []

    def view(self):
        return {"personas": [{"id": "ana", "role": "owner"}]}

    def ask_person(self, pid, q):
        return {"answer": "approvals above $300 go to #approvals"}

    def mark_build_complete(self, order_id, **kw):
        self.done.append((order_id, kw))

    def report_change_live(self, order_id, **kw):
        self.changed.append((order_id, kw))


class Deployer:
    def __init__(self, storage):
        self.storage, self.calls = storage, []

    def deploy(self, product_id, version, port, **kw):
        self.calls.append((product_id, version, kw))
        self.storage.insert_release(product_id, version, port=port, is_live=0)
        return port


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)                       # data/molds/ is written here
    c = open_db(tmp_path / "d.db"); init_db(c)
    st = Storage(c)
    llm = Script()
    monkeypatch.setattr(gp.llm_mod, "get_llm", lambda: llm)
    monkeypatch.setattr(gp.llm_mod, "child_env", lambda: {"LLM_MODEL": "scripted"})
    monkeypatch.setattr(gp, "_gate", lambda port: (True, "healthy"))
    return st, llm


def new_order(st, name="Larkspur Pantry"):
    st.create_order(order_id="O1", run_id="R1", kind="new_product", client_name=name,
                    request_text="Run our pantry subscriptions desk.",
                    world={"mcp_url": "https://w/mcp", "app_token": "a"})


def test_halden_keeps_its_own_pipeline_and_others_are_generic(monkeypatch):
    monkeypatch.delenv("HARNESS_CLIENT_MODE", raising=False)
    assert is_halden({"client_name": "Halden Trail", "request_text": ""})
    assert is_halden({"client_name": "", "request_text": "the Halden returns desk"})
    assert not is_halden({"client_name": "Larkspur Pantry", "request_text": "subscriptions"})
    monkeypatch.setenv("HARNESS_CLIENT_MODE", "halden")
    assert is_halden({"client_name": "Larkspur"})


def test_new_unseen_client_goes_from_order_to_live_with_a_saved_mold(env):
    st, llm = env
    new_order(st)
    w, d = World(), Deployer(st)
    out = run_new_product_generic(st, w, d, order_id="O1", run_id="R1")
    assert out["state"] == "live" and out["product_id"] == "larkspur-pantry"
    assert st.get_order("O1")["state"] == "live"
    assert st.get_mold("larkspur-pantry", 1)["parameters"]["approval_threshold_cents"] == 30000
    (pid, ver, kw), = d.calls
    assert kw["app_module"].endswith("generic_app:create_app") and json.load(open(kw["extra_env"]["MOLD_JSON"]))["version"] == 1
    assert w.done[0][1]["product_id"] == "larkspur-pantry"
    sha = w.done[0][1]["commit_sha"]
    assert len(sha) == 40 and st.get_live_release("larkspur-pantry")["commit_sha"] == sha   # the product repo's commit
    assert st.get_live_release("larkspur-pantry")["version"] == 1
    stages = {r["stage"]: r for r in st.conn.execute("SELECT * FROM stage_runs").fetchall()}
    assert stages["discover"]["model"] == "scripted" and stages["discover"]["tokens_in"] == 11   # ledger rows
    assert "no holdout" in stages["examine"]["notes"]                                           # gap is recorded


def test_a_failed_health_gate_does_not_go_live(env, monkeypatch):
    st, _ = env
    monkeypatch.setattr(gp, "_gate", lambda port: (False, "no model is configured"))
    new_order(st)
    out = run_new_product_generic(st, World(), Deployer(st), order_id="O1", run_id="R1")
    assert out["state"] == "failed" and st.get_order("O1")["stage"] == "gate_rejected"
    assert st.get_live_release("larkspur-pantry") is None


def test_change_order_builds_v2_from_the_live_mold_and_switches(env):
    st, llm = env
    new_order(st)
    w, d = World(), Deployer(st)
    run_new_product_generic(st, w, d, order_id="O1", run_id="R1")
    st.create_order(order_id="C1", run_id="R1", kind="change", product_id="larkspur-pantry",
                    client_name="Larkspur Pantry", request_text="Approval limit drops to $150.",
                    world={"mcp_url": "https://w/mcp", "app_token": "a"})
    out = run_change_generic(st, w, d, order_id="C1", run_id="R1")
    assert out["state"] == "live" and out["version"] == 2
    assert llm.change_seen["change_order"] == "Approval limit drops to $150."
    assert st.get_mold("larkspur-pantry", 2)["parameters"]["approval_threshold_cents"] == 15000
    assert st.get_live_release("larkspur-pantry")["version"] == 2           # switched
    assert d.calls[1][1] == 2 and w.changed[0][1]["version"] == 2
    assert len(w.changed[0][1]["commit_sha"]) == 40 and w.changed[0][1]["commit_sha"] != w.done[0][1]["commit_sha"]
    assert st.get_order("C1")["stage"] == "change_live"


def test_change_without_a_model_keeps_the_text_and_applies_no_invented_numbers(env, monkeypatch):
    st, _ = env
    new_order(st)
    w, d = World(), Deployer(st)
    run_new_product_generic(st, w, d, order_id="O1", run_id="R1")
    monkeypatch.setattr(gp.llm_mod, "get_llm", lambda: None)
    st.create_order(order_id="C1", run_id="R1", kind="change", product_id="larkspur-pantry",
                    client_name="L", request_text="Limit drops to $150.", world={"mcp_url": "https://w/mcp", "app_token": "a"})
    run_change_generic(st, w, d, order_id="C1", run_id="R1")
    m2 = st.get_mold("larkspur-pantry", 2)
    assert m2["parameters"]["approval_threshold_cents"] == 30000            # unchanged: not invented
    assert any("Limit drops" in r["text"] for r in m2["rules"]) and m2["unknowns"]

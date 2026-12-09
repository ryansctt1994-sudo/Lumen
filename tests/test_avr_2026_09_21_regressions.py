"""Regression tests for the ten counterexamples in LUMEN-AVR-2026-09-21.

One test (or small group) per counterexample CE-1..CE-10, so a regression
names the counterexample it reopens. The checks use an explicit helper
instead of bare ``assert`` so they still bite under ``python -O``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lumen import Chronicle, HardwareVeto, LatchState, Receipt, replay_ledger
from lumen.authority import WeaverVerifier
from lumen.replay_cache import SQLiteReplayCache
from lumen.skills.manifest import SkillManifest

REPO = Path(__file__).resolve().parent.parent


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def raises(exc, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc:
        return True
    return False


def ledger(tmp_path, n=5, name="audit.jsonl"):
    path = tmp_path / name
    chronicle = Chronicle(path)
    last = None
    for i in range(n):
        last = chronicle.append("EVENT", {"i": i})
    return path, last


def receipt(event, claim):
    return Receipt.create(
        actor_id="regression", event_hash=event["hash"],
        previous_event_hash=event["prev_hash"], policy_version="v0.1",
        proposal_payload=claim, admissibility_result="PASS",
        replay_result="PASS", verifier_id="regression",
    )


# CE-1 (H3): the verifier trusted a replay report built by the caller.
def test_ce1_handbuilt_report_without_ledger_is_refused(tmp_path):
    path, event = ledger(tmp_path)
    claim = {"claim": "x"}
    handbuilt = {"valid": True, "last_hash": event["hash"]}
    check(not WeaverVerifier().verify(claim, receipt(event, claim), handbuilt).authorized,
          "a report that names no ledger must not authorize")


def test_ce1_report_must_match_a_fresh_replay_of_its_ledger(tmp_path):
    real, _ = ledger(tmp_path, name="real.jsonl")
    _, other_event = ledger(tmp_path, n=2, name="other.jsonl")
    claim = {"claim": "x"}
    lying = dict(replay_ledger(real), last_hash=other_event["hash"])
    check(not WeaverVerifier().verify(claim, receipt(other_event, claim), lying).authorized,
          "a report whose tip differs from its ledger's replay must not authorize")


def test_ce1_genuine_replay_still_authorizes(tmp_path):
    path, event = ledger(tmp_path)
    claim = {"claim": "x"}
    check(WeaverVerifier().verify(claim, receipt(event, claim), replay_ledger(path)).authorized,
          "an honest replay of the ledger must still authorize")


# CE-2 (H1): an empty ledger disabled event binding.
def test_ce2_empty_ledger_does_not_authorize(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    claim = {"claim": "x"}
    fake = {"hash": "b" * 64, "prev_hash": None}
    check(not WeaverVerifier().verify(claim, receipt(fake, claim), replay_ledger(empty)).authorized,
          "an empty ledger must not authorize any receipt")


# CE-3 (L6, L8): a valid prefix, or a consistent rewrite, passed verify().
def test_ce3_truncation_is_caught_against_a_checkpoint(tmp_path):
    path, _ = ledger(tmp_path)
    checkpoint = Chronicle.checkpoint(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
    check(Chronicle.verify(path) is True, "a prefix is still self-consistent (documented)")
    check(Chronicle.verify(path, expected=checkpoint) is False,
          "truncation below a held checkpoint must fail")


def test_ce3_consistent_rewrite_is_caught_against_a_checkpoint(tmp_path):
    path, _ = ledger(tmp_path)
    checkpoint = Chronicle.checkpoint(path)
    entries = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    entries[1]["data"] = {"i": 1, "payload": "REWRITTEN"}
    prev = None
    for e in entries:
        e["prev_hash"] = prev
        e["hash"] = Chronicle.compute_hash({k: e[k] for k in
                                            ("timestamp", "event_type", "data", "metadata", "prev_hash")})
        prev = e["hash"]
    path.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in entries), encoding="utf-8")
    check(Chronicle.verify(path, expected=checkpoint) is False,
          "a rewritten history must not match a held checkpoint")


def test_ce3_growth_after_checkpoint_is_accepted(tmp_path):
    path, _ = ledger(tmp_path)
    checkpoint = Chronicle.checkpoint(path)
    Chronicle(path).append("EVENT", {"i": 5})
    check(Chronicle.verify(path, expected=checkpoint) is True,
          "appending after a checkpoint must still verify")


def test_ce3_replay_report_carries_checkpoint_result(tmp_path):
    path, _ = ledger(tmp_path)
    checkpoint = Chronicle.checkpoint(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
    check(replay_ledger(path, expected=checkpoint)["valid"] is False,
          "replay against a checkpoint must report truncation as invalid")


# CE-4 and CE-5: the E3 package verifier.
def _e3_tree(tmp_path):
    tree = tmp_path / "tree"
    shutil.copytree(REPO / "src", tree / "src")
    shutil.copytree(REPO / "scripts", tree / "scripts")
    env = {**os.environ, "PYTHONPATH": str(tree / "src")}
    gen = subprocess.run([sys.executable, "scripts/generate_e3_receipt.py"], cwd=tree,
                         env=env, capture_output=True, text=True)
    check(gen.returncode == 0, f"generator failed: {gen.stderr[-300:]}")
    return tree, env


def _verify_e3(tree, env):
    return subprocess.run([sys.executable, "scripts/verify_e3_package.py"], cwd=tree,
                          env=env, capture_output=True, text=True).returncode


def _rewrite_sibling_digest(tree):
    pkg = tree / "receipts/demo_receipt.json"
    digest = hashlib.sha256(pkg.read_bytes()).hexdigest()
    (tree / "receipts/demo_receipt.sha256").write_text(f"{digest}  receipts/demo_receipt.json\n")


def test_ce4_emptied_audit_log_is_refused(tmp_path):
    tree, env = _e3_tree(tmp_path)
    check(_verify_e3(tree, env) == 0, "honest package must verify")
    (tree / "receipts/demo_audit_log.jsonl").write_text("", encoding="utf-8")
    check(_verify_e3(tree, env) != 0, "an emptied audit log must fail verification")


def test_ce5_rewritten_claims_with_recomputed_sibling_digest_are_refused(tmp_path):
    tree, env = _e3_tree(tmp_path)
    pkg_path = tree / "receipts/demo_receipt.json"
    pkg = json.loads(pkg_path.read_text())
    pkg["demo_output"]["receipt"]["actor_id"] = "FORGED"
    pkg["demo_output"]["replay"]["entry_count"] = 99999
    pkg_path.write_text(json.dumps(pkg, indent=2, sort_keys=True) + "\n")
    _rewrite_sibling_digest(tree)
    check(_verify_e3(tree, env) != 0, "forged claims must fail even with a recomputed sibling digest")


# CE-6 (K1): a conflicting duplicate receipt_id was silently dropped.
def test_ce6_conflicting_duplicate_receipt_is_refused(tmp_path):
    cache = SQLiteReplayCache(tmp_path / "cache.sqlite")
    first = cache.insert("rid", {"d": 1}, None)
    check(raises(ValueError, cache.insert, "rid", {"d": 2}, first),
          "a second receipt with the same id and different data must be refused")
    check(cache.get_replay_report("rid")["data"] == {"d": 1}, "the first record must survive")


# CE-7 (HV1, HV2): anyone holding the latch could disable or reset it.
def test_ce7_unauthorized_disable_is_refused():
    veto = HardwareVeto(0.75)
    veto.evaluate(0.9, "fired")
    check(raises(PermissionError, veto.disable), "disable() without authority must be refused")
    check(veto.state == LatchState.TRIGGERED, "latch must stay triggered")


def test_ce7_unauthorized_reset_is_refused_and_reason_is_kept():
    veto = HardwareVeto(0.75)
    veto.evaluate(0.9, "fired")
    check(raises(PermissionError, veto.reset), "reset() without authority must be refused")
    check(veto.state == LatchState.TRIGGERED and veto.trigger_reason == "fired",
          "latch and its reason must survive a refused reset")


def test_ce7_authorized_reset_keeps_history_and_records_it(tmp_path):
    log = tmp_path / "veto.jsonl"
    chronicle = Chronicle(log)
    veto = HardwareVeto(0.75, authorizer=lambda action, token: token == "two-person-ok",
                        record=chronicle)
    veto.evaluate(0.9, "fired")
    check(veto.reset(authorization="two-person-ok") == LatchState.ARMED, "authorized reset arms the latch")
    check(veto.trigger_history and veto.trigger_history[-1]["reason"] == "fired",
          "the trigger reason must survive in history after reset")
    events = [e["event_type"] for e in chronicle.read_all()]
    check(events == ["VETO_TRIGGERED", "VETO_RESET"], f"trigger and reset must be recorded, got {events}")
    check(Chronicle.verify(log), "the veto record must verify")


# CE-8 (D2): evidence level was a bare self-assertion.
def test_ce8_high_evidence_level_with_fake_signature_is_refused():
    manifest = SkillManifest(name="s", version="1", description="", inputs=[], outputs=[],
                             evidence_level="E5", signature="TOTALLY_FAKE_SIGNATURE")
    check(raises(ValueError, manifest.validate_for_candidate),
          "E3+ without a verified signature must be refused")
    check(raises(ValueError, manifest.validate_for_candidate,
                 signature_verifier=lambda digest, sig: False),
          "E3+ with a signature the verifier rejects must be refused")
    unsigned = SkillManifest(name="s", version="1", description="", inputs=[], outputs=[],
                             evidence_level="E4")
    check(raises(ValueError, unsigned.validate_for_candidate,
                 signature_verifier=lambda digest, sig: True),
          "E3+ with no signature must be refused even by a permissive verifier")


def test_ce8_low_evidence_level_and_verified_signature_pass():
    SkillManifest(name="s", version="1", description="", inputs=[], outputs=[],
                  evidence_level="E1").validate_for_candidate()
    signed = SkillManifest(name="s", version="1", description="", inputs=[], outputs=[],
                           evidence_level="E3", signature="ok")
    signed.validate_for_candidate(signature_verifier=lambda digest, sig: sig == "ok")


# CE-9 (M18): replacing Chronicle.verify with ``return True`` went unnoticed.
def test_ce9_verify_rejects_a_modified_entry(tmp_path):
    path, _ = ledger(tmp_path)
    lines = path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[2])
    entry["data"]["i"] = 99
    lines[2] = json.dumps(entry, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    check(Chronicle.verify(path) is False, "verify() must reject a modified entry (kills M18)")


# CE-10 (C6): NaN reached hashed payloads.
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_ce10_nonfinite_values_are_refused(tmp_path, value):
    check(raises(ValueError, Chronicle.compute_hash, {"n": value}), "Chronicle must refuse non-finite")
    check(raises(ValueError, Chronicle(tmp_path / "a.jsonl").append, "EVENT", {"n": value}),
          "append must refuse non-finite")
    check(raises(ValueError, Receipt.hash_payload, {"n": value}), "Receipt must refuse non-finite")

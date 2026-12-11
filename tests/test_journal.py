import pytest
from sanhar_desk.journal import Journal, JournalError


def test_append_chain_and_reload(tmp_path):
    p = tmp_path / "j.jsonl"
    j = Journal(str(p))
    j.append("a", "spotter", data={"x": 1})
    j.append("b", "researcher", reason="r")
    j2 = Journal(str(p))
    evs = j2.events()
    assert [e["seq"] for e in evs] == [1, 2]
    assert j2.append("c", "recorder")["seq"] == 3


def test_tamper_detected(tmp_path):
    p = tmp_path / "j.jsonl"
    j = Journal(str(p))
    j.append("a", "spotter", reason="original")
    p.write_text(p.read_text().replace("original", "edited"))
    with pytest.raises(JournalError):
        j.events()
    assert j.health()["ok"] is False


def test_sensitive_fields_redacted(tmp_path):
    j = Journal(str(tmp_path / "j.jsonl"))
    ev = j.append("a", "spotter", data={"private_key": "abc", "nested": {"seed": "x"}, "token_program": "ok"})
    assert ev["data"]["private_key"] == "[REDACTED]"
    assert ev["data"]["nested"]["seed"] == "[REDACTED]"
    assert ev["data"]["token_program"] == "ok"


def test_write_failure_raises(tmp_path, monkeypatch):
    j = Journal(str(tmp_path / "j.jsonl"))
    monkeypatch.setattr(j, "_write", lambda line: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(JournalError):
        j.append("a", "spotter")
    assert j.health()["ok"] is False

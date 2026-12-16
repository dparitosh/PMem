import pytest

from backend.agentic_service.prompt_security import validate_summary

IDS = ['rec-1', 'rec-2']


def test_strict_mode_requires_citations(monkeypatch):
    monkeypatch.delenv('COMPANION_CITATION_MODE', raising=False)
    with pytest.raises(ValueError):
        validate_summary('The bearing fit was reworked.', IDS)


def test_lenient_mode_accepts_uncited_text(monkeypatch):
    monkeypatch.setenv('COMPANION_CITATION_MODE', 'lenient')
    assert validate_summary('The bearing fit was reworked.\n\nC3 clearance was fitted [evidence:rec-1].', IDS)


def test_lenient_mode_still_rejects_unknown_citation_and_json(monkeypatch):
    monkeypatch.setenv('COMPANION_CITATION_MODE', 'lenient')
    with pytest.raises(ValueError):
        validate_summary('Reworked [evidence:rec-9].', IDS)
    with pytest.raises(ValueError):
        validate_summary('{"answer": "x"}', IDS)


def test_invalid_mode_is_refused(monkeypatch):
    monkeypatch.setenv('COMPANION_CITATION_MODE', 'off')
    with pytest.raises(ValueError):
        validate_summary('Reworked [evidence:rec-1].', IDS)

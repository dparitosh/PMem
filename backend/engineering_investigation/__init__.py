"""Engineering investigations written by the user as free text.

Independent of the OEM NPI module. Flow: the user pastes an analysis; a bounded language-model call
proposes structured fields; the user reviews and corrects them; only a confirmed, validated draft is
calculated with the generic change-investigation engine (backend/agentic_service/change_investigation.py).
Nothing is written to a source system.
"""

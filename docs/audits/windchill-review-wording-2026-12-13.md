# Reviewer named in Windchill only after a real review (2026-12-13)

**Problem:** for an accepted agent draft, EIF wrote "Confirmed by <record owner>" (EIF_RCA) and "Selected: ... by <record owner>"
(EIF_RECOMM_OPTION) and put "Approved by" in the attached reports, although nobody had reviewed the result.

**Now:** a draft says "Drafted by the EIF agent ... Not yet confirmed by a reviewer" or "Proposed by the EIF agent ... Not yet selected
by a reviewer", first in the field so the length limit cannot cut it off. A reviewer is named only after confirming or selecting in EIF;
that result is written to Windchill with its own report (`-confirmed` or `-selected` in the file name).

**Unchanged:** the EIF_STATUS sequence, and records already in Windchill. Results sent with the former wording are recognised and not
rewritten; checked for all four CAPAs EIF currently writes. They change only when the result changes or a reviewer confirms it.

Checks: 247 Windchill tests passed, 1 skipped. Not checked against live Windchill, which is offline.

**Follow-up, same day (live Windchill):** nine CAPAs still carry the former sentence: 0000000004, 0000000005, 0000000008, 0000010010,
0000010011, 0000010012, 0000010013, 0000010014 and 0000010017. EIF holds no review for any of them. EIF now corrects the sentence when
it reads a CAPA (Companion answers, decision history) and recognises the current wording in the decision history, which it had missed.
The text and the attached reports in Windchill are unchanged; correcting them needs an approved write.

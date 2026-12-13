# Reviewer named in Windchill only after a real review (2026-12-13)

**Problem:** for an accepted agent draft, EIF wrote "Confirmed by <record owner>" (EIF_RCA) and "Selected: ... by <record owner>"
(EIF_RECOMM_OPTION) and put "Approved by" in the attached reports, although nobody had reviewed the result.

**Now:** a draft says "Drafted by the EIF agent ... Not yet confirmed by a reviewer" or "Proposed by the EIF agent ... Not yet selected
by a reviewer", first in the field so the length limit cannot cut it off. A reviewer is named only after confirming or selecting in EIF;
that result is written to Windchill with its own report (`-confirmed` or `-selected` in the file name).

**Unchanged:** the EIF_STATUS sequence, and records already in Windchill. Results sent with the former wording are recognised and not
rewritten; checked for all four CAPAs EIF currently writes. They change only when the result changes or a reviewer confirms it.

Checks: 247 Windchill tests passed, 1 skipped. Not checked against live Windchill, which is offline.

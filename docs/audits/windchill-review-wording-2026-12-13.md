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
The attached reports in Windchill are unchanged.

**Correction in Windchill (approved by the user, same day):** with `WINDCHILL_ATTRIBUTE_WRITE_ENABLED=true` the poller now replaces that
sentence once per CAPA, only when EIF holds the result and nobody reviewed it. Status, source id, reports and agent runs stay. The earlier
text is kept in the poller state (`review_text`). An outage does not use up the three tries. Windchill was unreachable when this was
added, so the correction had not yet been seen on live records.

**Outage message:** a gateway error while connecting now says that the Windchill server behind it may be stopped or unreachable.

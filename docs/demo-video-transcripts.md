# Video transcripts: EIF live demos

These recordings are silent screen captures of the running app, so there is no spoken audio to transcribe. Each transcript below is a timestamped narration of what is on screen, written from frames of the video. It can be read alongside the video or used as a voice-over script. Times are approximate (±5 s).

Videos are in `C:\Users\Admin\AppData\Local\Temp\claude\s\332311628307\scratchpad\`.

---

## Series 1: Ontology stack (`series-ontology.mp4`, 1:32)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Ontology & Vocabularies, **Ontology stack** tab | "Every ontology EIF uses sits in one of four layers. Each layer builds on the one below it, and each ontology shows one current version, with older versions kept as history." |
| 0:03 | Layer 4: Business and decision ontologies | "At the top are the business ontologies: the Decision ontology, plus the Engineering ODS ontologies for HeartSense, follow-up investigations and historical decisions. All are approved." |
| 0:11 | Layer 3: Standards, domain and source-system models | "Layer 3 holds the PLM source models aligned to industry standards. Teamcenter PLMXML to AP242 and Windchill to AP242 are registered as drafts. AP239, AP243, QIF, SysML, B2MML, BatchML and JEP30 are shown honestly as *not registered yet*." |
| 0:27 | Layer 2: Application ontology | "Layer 2 is the EIF business core: the shared vocabulary for physical parts, documents, requirements and manufacturing." |
| 0:42 | Layer 1: Industry foundation | "At the base is the industry foundation, PCA IDO (ISO 23726) and the DIN EN 61360 property model. It ships with EIF." |
| 0:50 | **Open** on the Decision ontology goes to the Taxonomy / OWL view | "Opening the Decision ontology: version 1.1, approved, with 16 classes, 24 properties and 33 axiom relationships." |
| 1:05 | Graph Explorer loads the Decision ontology | "In Graph Explorer the same ontology is a connected graph." |
| 1:13 | Pointer moves over the nodes | "Here are the core decision concepts: decision case, options, disposition, evidence and findings, and how they link to change requests." |
| 1:29 | End | — |

## Series 2: A change end to end (`series-change.mp4`, 1:44)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Changes list | "This is every Windchill change EIF handles, with its Windchill state, EIF stage, affected parts and next action." |
| 0:13 | Change **10027**, Summary tab | "Change 10027: outer race micro slip, housing fit loss under thermal load. It affects ASM-ROT-1500 and SHAFT-1500 and is now closed." |
| 0:30 | Impact tab | "Impact: 2 affected parts, 1 top assembly to re-verify, 5 parts in scope and 18 quality records on these parts. Each part shows where it is used and what it contains." |
| 0:39 | Graph impact, ASM-ROT-1500 | "Graph impact runs inside the change, one tab per affected part. It finds the business object, Rotor Bearing Assembly Rev B.3, ready for an agent investigation." |
| 0:56 | Root cause tab | "Root cause shows the linked nonconformances, NC-IM-0002 and NC-IM-0001, with the problem, the occurrence cause and the review status." |
| 1:14 | Engineering investigation tab | "The engineering investigation records the decision (*needs evidence*), its rationale and next action, the approvals, and what was written back to Windchill." |
| 1:22 | Disposition analysis | "The disposition analysis shows which checks were met. EIF holds the decision until the evidence is there." |
| 1:40 | Review & approval tab | "Review and approval: the change request was reviewed, the change order authorized and released, and each step is logged with who did it and when." |
| 1:44 | End | — |

## Series 3: Chat answers from decision records (`series-chat.mp4`, 1:28)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Home, chat box | "The chat answers in plain language from EIF's records." |
| 0:03 | First question is typed and answered | "The first question is about the bearing slip problems on SHAFT-1500. The answer lists each change on that part with its disposition, why, recommendation, next step and assigned reviewer." |
| 0:11 to 1:03 | Scrolling through the answer | "Each change reads the same way: it needs evidence and is on hold, it is linked to its CAPA and occurrence cause, it has a recommended set of options, and its assigned reviewer is the Windchill owner with review pending. These come from the decision records, the same source as the PDF report." |
| 1:10 | Second question: "Which change control decisions were made on SHAFT-1500, and what is their disposition, recommendation and reviewer?" | "A second question asks directly for the change control decisions." |
| 1:17 to 1:25 | The answer arrives | "The answer gives the same decisions, matching the records." |

## Series 4: Engineering Insights (`series-insights.mp4`, 1:12)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Engineering Insights: What-if impact, Similar Parts, Process Context | "Engineering Insights holds the analyses you run before a change exists." |
| 0:09 | What-if impact, SHAFT-1500 | "What-if impact: enter SHAFT-1500 and find business objects. EIF finds the rotor shaft bearing seat revision B and the rotor shaft, each with its engineering identity." |
| 0:39 | Similar Parts, SHAFT-1500 | "Similar Parts compares parts by their engineering properties before you reuse one. For SHAFT-1500 it finds the matching shaft and the IM-1500 induction motor record." |
| 1:09 | Process Context, ASM-ROT-1500 | "Process Context shows the processes around a part or assembly, here ASM-ROT-1500." |
| 1:12 | End | — |

## Series 5: Learning (`series-learning.mp4`, 0:40)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Changes, Root cause analysis view, loading from Windchill | "Learning starts when a CAPA reaches closure." |
| 0:08 | Quality process table | "The quality process table shows which agent ran on each record (learning agent, RCA agent, solution recommendation agent) and the result." |
| 0:11 | CAPA 0000010029 is selected; View last report | "Opening the summary report for CAPA 0000010029, outer race micro slip." |
| 0:15 | Report sections | "The learning agent writes the closing report: problem, root cause (occurrence and escape), actions taken, effectiveness and related changes. Every statement cites its evidence." |
| 0:25 | Outcome and gaps | "The outcome is *effective*, and what the evidence does not show is listed openly." |
| 0:28 | Lessons learned | "It proposes one lesson for later work on the same parts: verify the shaft machining process and control bearing batch variation to prevent inner race micro slip, on ASM-ROT-1500. A person keeps or drops each lesson and confirms the review before it is used." |
| 0:40 | End | — |

---

## Memory demo v2 (`memory-demo-v2.mp4`, 5:01)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Home chat: "Why does SHAFT-1500 keep having bearing slip problems?" | "We ask why SHAFT-1500 keeps having bearing slip problems, and EIF retrieves graph evidence." |
| 1:28 | Answer with an evidence table | "The answer lists the records found: the rotor shaft bearing seat, the bearing assembly and the bearing components, each with its source. A note says the language model was unavailable, so the retrieved evidence is shown as it is." |
| 1:53 | Knowledge graph and Decision memory on Home | "Below the chat are the knowledge graph and decision memory." |
| 2:18 | Memory insights, Decision memory | "Decision memory lists every change decision with its kind, review state and how it was carried out." |
| 2:43 | Short-term memory | "Short-term memory holds what was asked recently: the SHAFT-1500 question appears several times." |
| 3:08 | Long-term memory | "Long-term memory: 29 quality records analysed, 22 of 66 causes supported by evidence, 40 actions proposed. Material and design causes come up most often, and SHAFT-1500 and ASM-ROT-1500 are the parts that keep having problems." |
| 3:33 | Decision ontology in Taxonomy / OWL | "The Decision ontology defines this memory: 16 classes and 24 properties." |
| 3:59 | Graph Explorer | "Graph Explorer shows the decision ontology's classes and relationships." |
| 4:49 | Back to chat: a question about change control decisions | "Finally a second question about the change control decisions." |

## Memory demo v3 (`memory-demo-v3.mp4`, 13:53)

This is a longer take of the same flow, with long still stretches while answers load.

| Time | On screen | Narration |
|---|---|---|
| 0:00 to 5:12 | Chat answer to the SHAFT-1500 bearing slip question, with its evidence table | "The first answer lists the retrieved records. The screen stays on it while the answer is read." |
| 6:22 | Memory insights, Decision memory list | "Decision memory includes event processing, data-flow runs, and the Windchill AP242 ontology loads and merges." |
| 7:31 | Decision ontology 1.1 in Taxonomy / OWL | "The decision ontology behind it." |
| 8:41 | Typing: "Which change control decisions were made for SHAFT-1500, and what disposition and evidence did each have?" | "A second question on the change control decisions." |
| 9:50 to 13:53 | The answer | "In this take the chat says it could not identify the part in the retained records. This is the older behaviour, before chat answers came from the decision records." |

## Memory demo v4 (`memory-demo-v4.mp4`, 6:05)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Chat: "Why does SHAFT-1500 keep having bearing slip problems?" | "We ask about SHAFT-1500 bearing slip." |
| 0:45 | Evidence table | "EIF answers with the retrieved records and cites each one." |
| 1:16 to 1:46 | Memory insights, Decision memory | "Decision memory lists the change decisions and their status." |
| 2:16 | Long-term memory | "Long-term memory: causes supported by evidence, actions proposed, and the parts with repeated problems." |
| 2:47 | Decision ontology in Taxonomy / OWL | "The Decision ontology, approved." |
| 3:17 to 3:48 | Graph Explorer, ontology view | "Its classes as a graph: cause findings, plans, criteria and evidence." |
| 4:18 | Chat: "Show recent change control decisions with their disposition and evidence" | "A second question asks for recent change control decisions." |
| 4:49 to 6:05 | Answer with dated decisions | "The answer lists the recent decisions with their evidence; some property values are reported as incomplete." |

## Memory demo v5 (`memory-demo-v5.mp4`, 7:44)

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Chat: "What causes the bearing slip problems on SHAFT-1500?" | "We ask what causes the bearing slip problems on SHAFT-1500." |
| 0:58 to 2:15 | Answer | "From the graph evidence, the problems relate to the geometry of the rotor shaft bearing seat. The answer lists the limits of the evidence and suggests a next action: a closer look at bearing geometry and clearance." |
| 2:54 | Memory insights, Decision memory | "Decision memory: every decision with its review and delivery status." |
| 3:33 | Short-term memory | "Short-term memory shows the questions asked in the last day." |
| 4:11 | Ontology page, merged Windchill AP242 draft | "The merged Windchill to AP242 ontology draft." |
| 4:50 | Graph Explorer | "The ontology as a graph." |
| 5:29 to 7:44 | Second chat answer | "A second answer explains that the inner bearing cooling procedure caused the slip. A change order was issued to restore the bearing seats to nominal dimensions, and its effectiveness was verified by testing. Next action: check that all affected parts were reworked and cleared." |

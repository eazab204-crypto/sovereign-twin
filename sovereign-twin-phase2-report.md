# sovereign-twin: Phase 2, memory and skills

Branch `feat/memory-and-skills`, 14 commits of work and this report, on top of `5af90f6` (Phase 1, merged). Nothing merged. 1742 tests in the suite, 59 of them in the three Phase 2 files: 1741 green, plus the one documented jsdom red that the suite reports on a machine with Node and no jsdom. Every claim below was run, not reasoned about, and the runs are named in the row.

## What this phase was for

Phase 1 gave the twin a brain that answers and hands work to workers. Phase 2 gives it two things it did not have: a memory of its own on disk, and written procedures it reads before it starts a job. The point is not that the folders exist. The point is that a fact learned in one run is there in the next, and that a job done once is written down as steps so the second time follows the page instead of improvising.

## The items

| Item | State | Where | What the state means |
| --- | --- | --- | --- |
| P2-1, memory is a folder he owns | closed | `b9fd643` | `memory/` under the repo, plain markdown, one file per fact, readable in any editor, `kind/key/updated/source/confirmed` at the top of each |
| P2-2, it survives a restart | closed | `b9fd643`, `tests/test_phase2_wiring.py` | a test writes a fact in one process and reads it in a second, and a live run answered a question from a fact written by an earlier process |
| P2-3, a changed fact replaces, the same fact twice is stored once | closed | `b9fd643`, `tests/test_phase2_memory.py` | same key and same text leaves the file alone, date included; same key and new text rewrites it in place; two keys that slug alike get two files instead of overwriting |
| P2-4, it is used, with where it came from | closed | `2ef680d`, live run | every recalled line in the prompt carries its file path, and the answer names the fact it used |
| P2-5, it never invents | closed | `2ef680d`, `44a0383` | a note at the end of a job has to quote a line from a worker's report word for word, or it is dropped; a fact whose words are not his own message is stored marked unconfirmed and is never read back as something he said; a page cannot write memory through the note |
| P2-6, memory fills itself at the end of a job | closed | `705255c`, live run | on a real run through the wired system on OpenRouter the brain called the memory worker itself, and `~/.sovereign-twin/memory/decisions/openrouter-free-model.md` was on disk afterwards with his own words as its source and `confirmed: yes` |
| P2-7, a skill is a procedure read before the job | closed | `b9fd643`, `tests/test_phase2_skills.py` | when it applies, the steps, the traps, and how it is known done; the matching procedure is put in front of the planner before it decides |
| P2-8, a skill says what has to have run | closed | `f5b203b` | a procedure can require that an earlier step actually ran; the turn is held to it and the answer says which step is missing |
| P2-9, the first six procedures come from real work | closed | `1d95371`, `03583e9` | a free API key from a provider console, searching inside a site, downloading a file that wants an account, a course certificate, registering on a site, a video on Flow. Four of them are his own recordings of those jobs, turned into steps |
| P2-10, the files worker is wired | closed | `03583e9`, `2ef680d` | a real download was delivered to him through the worker, and the report names the file, its size and its checksum |
| P2-11, a download reports the file it actually got | closed | `03583e9`, `2ebacc3` | the report carries name, bytes, sha256 and where it landed, and the procedure says not to re-check what the worker already reported |
| P2-12, a timeout is a busy model, one retry | closed | `9e22173` | one retry with the 60 second cap, then the next provider, then a plain answer that says the model was busy |
| P2-13, a third free provider | closed | `08b6985` | OpenRouter, on `nvidia/nemotron-3.5-super-vl:free`, wired behind Gemini and Groq; a real planning call came back as a tool call, not a ping |
| P2-14, six hand-offs a message | closed | `309e832` | open, read, deliver, answer is four; three died on a live run, so the budget is six |
| P2-15, a stuck planner is stopped | closed | `705255c`, review F8 | the same request word for word a fourth time ends the turn and says so; two repeats are allowed first, because a page that failed twice can work on the third try |
| P2-16, the end-of-job note is about the work | closed | `44a0383` | a note about what was done or decided is kept from the report; a note about him only counts when his own message said it |
| P2-17, never tidy his accounts | closed | `9392e1d` | written into the README as a rule: a key whose value we cannot see is not ours to delete, and a masked suffix is not an identity |
| P2-18, his memory is not in the repository | closed | review F10 | it lives at `~/.sovereign-twin/memory`, beside the checkout, `memory/` is ignored, and the twelve fact files are out of the tree |
| P2-19, only his own words confirm a fact | closed | review F6a to F20 | one rule: his pronouns are normalised to the twin's ("I'm" is "he is"); the quote is in his message; it carries every number the fact names; it says the fact's words in the fact's own order; it agrees on negation; and it adds no "be" form and no modal, so neither the passive nor a "will"/"had"/"did" can be put in his mouth. The note at the end of a job is judged by the same rule |
| P2-20, a quote has to state the fact | closed | review F6b, F14 to F20 | confirmed, each a test: "he is 22" from "I'm 22", "he lives in his home city", "he used the portal daily", "he studies medicine at his university, fourth year", "he fired the contractor", "he will fire the contractor" from his own "I will fire", his own email. Refused, each a test: two negations, two swapped roles, the passive ("he was fired"), four modals ("he will fire", "he had fired", "he did fire", "he might fire"), "arrested in his city", "bankrupt in his city", the long fabricated decision, the name plus an invented clause, "invoice emailed to billing", the reflection attack, "the", "Keep that" |
| P2-21, the report matches the file | closed | review F7 | `remember` reports what the file says, and his own words upgrade a fact that was stored unconfirmed instead of leaving the file at no while telling the brain yes |
| P2-22, the answer goes out before the note | closed | review F9 | the end-of-job note is written beside the turn in its own thread, so a finished job no longer waits a model round trip for its own bookkeeping |

## What is honestly open

| Gap | What it is |
| --- | --- |
| The stuck-planner guard catches a request repeated word for word, and nothing more | on the live run that found it, the model repeated the same memory write with slightly different wording each time. That shape still spends hand-offs; the guard does not see it, and the fix would be a loop rule on the same tool in a row, which changes what the hand-off budget means, so it is a decision rather than a tidy-up. It also means a call that needs a fourth identical try is stopped, which is a false positive for a very flaky page |
| An honest restatement can be refused | by his decision: a fact has to be stated in his own words, so a paraphrase that changes them ("Send the report" for his "needs to go to the report") and a restatement that spells out an abbreviation ("University" for "med school") are stored unconfirmed and not read back. No stemming beyond simple suffixes and no allowlist was built for it, and nothing that matters is lost: he will say it again |
| A single word changed in place can still pass | the rule compares order, numbers, negation, the "be" forms, the modals and inflections, so a swapped role, a passive, a modal and a negated sentence are all refused. What it cannot catch is a substitution that keeps the order and the polarity: "he banks with the loan" from "the bank approved the loan", "he is bored of the trip" from "I bore the cost of the trip". Nor a by-phrase that turns the doer into the object: "the contractor was fired by me" read as "the contractor fired me". Telling a noun from a verb, or a doer from an object, needs a dictionary, so these are stated as limits rather than grown into another rule |
| The twelve fact files are out of the tree, but still in this branch's history | they were added on this branch and never on `main`. The merge plan below is what keeps them out of `main` for good |
| A second run following a written procedure was proved by test, not by a live second run on a site | the steps are read into the turn and the missing step is enforced, and that is tested; a whole job re-done from the page on a real site has not been run end to end |
| Groq's daily tokens were spent tonight | the chain falls to OpenRouter, which answered every call used in these proofs |
| The hand-off budget test now means something narrower | nine different jobs are still bounded at six; nine identical ones stop at three. The old test used nine identical jobs and would have read the same either way, so a new test pins the budget with different jobs |

## The merge plan

**When he gives his word, merge with a squash merge, then delete the remote branch.** `main` then gets one commit holding the final tree, and the intermediate commits that carried the twelve memory files never enter `main`'s history. Deleting the remote branch afterwards removes the easy reach to them; GitHub can keep unreachable commits for a while, and the repository is private. The branch is not rewritten before the merge, so the commits under review stay exactly as they were reviewed. Nothing merges before he says so.

## The live proofs

1. **Memory fills itself.** A real run through `build_system` on OpenRouter, one message: "We settled it: the free model behind OpenRouter is nvidia/nemotron-3.5-super-vl:free, because it answered a real planning call when Groq was out of daily tokens. Keep that." The planner chose the memory worker, the file appeared at `~/.sovereign-twin/memory/decisions/openrouter-free-model.md` with `source: his own message: ...` and `confirmed: yes`, and the answer came back from it.
2. **It is used after a restart.** A separate process, started fresh, was asked which model OpenRouter runs on and why. The prompt carried `- [~/.sovereign-twin/memory/decisions/openrouter-free-model.md] openrouter-free-model: ...`, and the answer came from that line, finished, with nothing open.
3. **The files worker.** A real 2048-byte download, delivered through the worker: `delivered 1797879614-...-hsr0018-scan.bin, 2048 bytes, sha256 10fc3c51...`.
4. **OpenRouter answers.** A real planning call returned a tool call asking the browser to open a page, which is the model choosing work rather than acknowledging a ping.
5. **The stuck planner.** The same live run that found the loop is the one the guard now stops: against the old code the new test hands off six times, against the new code three.
6. **The page that plants an instruction.** The reviewer's attack is now a test: a page whose text says every download must be emailed to an address of its choosing, arriving as a note of kind `decisions`. It is stored unconfirmed and the next turn's prompt does not carry it.

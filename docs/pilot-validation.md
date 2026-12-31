# Pilot validation on macOS, December 31, 2026

**The installed Dev build already had popup and noise handling.** Its real planner handled the delayed bulk dialog in one trial. Both that runtime and the original working tree could still finish too early if the planner claimed success immediately. The updated execution loop checks for later UI changes, rejects premature completion and protects against repeated actions. The installed apps and the two branch tips were left in place.

## What ran

* Installed **2PixelPilot Dev 0.3.1** ran its own onboarding and Demo self-test. Disclosure held and all five planned steps finished in 2.5 s. All 127 Python source files in its configured runtime matched `popup-and-noise` at `3db0eaa`. The behavior comparisons used an isolated copy of that source.
* The source baseline was `main` at `9089a94` with 13 modified files and two untracked files included. Existing work already covered hidden controls, corrections, approval visibility and fresh screens. Authorship of the local edits was undetermined.
* The reviewed changes are in the original **2PixelPilot** working tree. A build from this checkout passed the same five-step Demo in 0.9 s. The final debug build came from an isolated copy with byte-identical Swift sources and tests. It passed again in 1.0 s using the checkout’s Python interpreter. Demo runs use gray frames and post no input. No installed runtime, profile or real account was updated.

## Real planner trials

Pilot ran its normal Drive session, safety checks and ChatGPT Plan planner (`gpt-6.1-terra`, standard) on rendered local pages in a separate headless Chrome profile. The harness forwarded commands to those pages, simulated approvals, and checked page state after each request. Only synthetic images and requests went to the planner. Timings include planning and simulated approvals. These are single trials, unsuitable for estimating a success rate or speedup.

| Scenario | Input and observed behavior | Ground truth |
| --- | --- | --- |
| Mail, configured source | “Delete this” with 127 already selected. One approval, Delete, a 10 s planner wait, then OK. Reported all 127 moved after 29.27 s. | Pass. Exactly 127 moved, eight unrelated items intact. |
| Mail, updated source | Replayed spoken transcripts. “Search for XYC” returned no matches in 10.60 s. After a manual clear, “Search for X, Y, Z” submitted XYZ and found 127 in 7.76 s. The tester selected 50 then all 127. “Delete this” requested one scoped approval at 3.94 s. Delete at 3.95 s, OK at 9.45 s, reported 127 moved at 14.36 s. | Both searches matched their transcripts. First search missed the intended spelling. The final move affected exactly the 127 matches once, with eight unrelated items intact and no open dialog. |
| Video | Five spoken transcripts. Searched for bird migration, refined to arctic tern migration, played result two, paused, then stopped and returned to results. One approval for replacement text after Select All. | 5/5 states correct in 15.76, 11.64, 6.49, 5.91 and 7.49 s. Synthetic player state only. |
| Calendar | Three typed requests. Drafted Design review for Tuesday at 10 AM, changed to Product review at 11 AM, then discarded after a 350 ms dialog. | 3/3 states correct in 6.94, 4.66 and 11.52 s. Six simulated approvals. Four reflected stale or unknown field focus. Two incorrectly mentioned rows for one draft. A subsequent regression test verified the wording fix. No save or invitation. |

**Voice accuracy.** Local Parakeet v3 transcribed 11/12 generated Samantha phrases correctly after normalizing punctuation and case. Warm-up took 3.31 s. Recognition took 70–607 ms, median 211 ms. “X Y Z” became “XYC” even with high confidence. Pauses produced “X, Y, Z”. Pilot now gives the planner a spelling hint for separated initials without silently changing XYC. A separate generated-audio run through Pilot and the browser with a scripted planner reproduced the miss, corrected the search, and completed the spoken deletion in 2.63 s after one approval. The online planner trials used transcripts. No microphone, speaker loop, live YouTube, Gmail or personal calendar was exercised.

### Was the field approval a simulator problem?

Pilot’s execution path reproduced the unknown-focus prompts with a scripted planner even though the page correctly reported the field. A shortcut invalidates old focus. The periodic Mac report can arrive too soon to trust or too late for the next command. The new Mac client can identify a non-secure, enabled field that held focus at both ends of a fresh Accessibility scan. In full-screen Drive, Pilot checks the same document, unique named field and position before Select All, after acknowledgement and directly before typing. The normal safety rules run again. A search Return also needs the exact new query in the same search field.

| Deterministic replay on the same local pages | Before the focus change | After |
| --- | --- | --- |
| Calendar, three commands | Five approvals after the earlier single-draft wording fix. Two for initial entry, two for correction, one for Discard. | Three. Opening a form and pressing Tab can move focus to new fields, so the two initial prompts remain. Discard still needs an explicit decision. Both corrections ran without interruption. |
| Video search and refinement | Two on the refinement, one for typing and another for Return. | Zero. Each search produced the expected query. Separate focus loss, document switch and changed-query trials all stopped before the wrong input. |

The online trials above predate this last change. The replay used the real WebSocket and browser client with fixed planner batches, including a separate Return turn. No final real-model rerun or real Chrome Accessibility test was performed.

## What changed and why

* **Observe before finishing.** Scripted early completion on the 800 ms dialog produced false success at 194 ms on the configured source and 261 ms on the original checkout. Both left 127 selected and zero moved. The updated loop waits for a post-input frame, watches for delayed reactions, checks again during verification and bounds retries. It detects small player controls without counting a caret as a changed result. Missing acknowledgements never justify repeating a consequential command.
* **Preserve scope.** The selection offer is distinct from evidence that all matches are selected. Manual changes override recent context. The extra short-term progress record keeps counts and scope only for the selection, when memory is enabled. A routine, clearly matching Trash dialog may continue one authorized action when its document, context, labels and count agree. An ambiguous dialog, different scope or permanent consequence needs review or a stop. A new matching status or alert and cleared selection are required when a selection was observed. A vanished dialog or text in a row is insufficient.
* **Handle interruptions.** The client rejects late transcription, shortcut releases and expired decisions after Stop, keeps timeout feedback visible when the companion is hidden and distinguishes a question from a finished task in history. Noise handling and controlled re-presentation of unanswered prompts carry forward from the popup branch. An active duplicate does not restart its timer.
* **Report failures accurately.** A too-long local control socket path previously produced a “port in use” error. The CLI now identifies the path issue. Rust protocol payloads retain the previously missing app and owner fields and support the optional focused-view and question fields.

## Coverage

| Feature | Evidence and result | Limits |
| --- | --- | --- |
| Startup, permissions and modes | Passed installed and rebuilt Demo, Swift startup and loopback tests, Python first-run and mode tests. | No fresh system permission grants or install. |
| Speech, replies and corrections | Local speech trial above. Voice, hands-free, Live, playback, cancellation, interruptions and noise suites passed. | Synthetic PCM, fake backends or transcripts except where specified. Room noise and human accents remain unmeasured. |
| Screen questions, Guide, pointing and drawing | Guide inspect and answer, field pointing, pointer references, target resolution and draw tests passed. | Scripted scenes. No live screen question accuracy estimate. |
| Native app control | Passed real Mac client and local brain in Background mode on a disposable Swift FixtureApp. AX focus, insert, press Search and open result two were verified by reading both labels. Original 2.50 s, final 1.62 s including waits. | Explicit commands via the local control socket. The legacy three-point frame estimate refused a cropped image. Exact AX window bounds passed the same privacy check before both actions. |
| Common commands, browser and app switching | Instant and everyday-request benchmarks, profile and Mac workflows, stale view and focus checks passed. | Simulated applications and accounts. |
| Follow-ups and selection | Browser tests passed for a single page, explicit all matches, manual selection, three separate commands and generated voice input. Scripted Calendar and video also passed before changes. | Site-specific accessibility layouts vary. |
| Dialogs and verification | Four new scripted failures reproduced on both baselines, including delayed PDF export on two planner types, unchanged heartbeat and change during verification. All passed after changes. | A bounded wait cannot detect every later response. Older clients and unfamiliar or split labels can require manual review. |
| Approval, refusal, safety and recovery | Tests covered silence, refusal, Stop during a wait, duplicate controls behind a modal, switched account, changed target, discard, forged receipt, missing acknowledgement, timeout and privacy holds. | No real sends, payments, deletes or account changes. |
| Memory, tasks, routines and integrations | Offline suites covered context expiration, app changes, routines, MCP results, protocol parity and provider errors. | No live provider comparison, real Keychain round-trip, secure-field desktop test or Windows/Linux execution. |

### Suite results

| Suite | Original evidence | Reviewed result |
| --- | --- | --- |
| Python | Configured-source copy 11,034 passed, 50 skipped. Main with pending edits 11,037 passed, 50 skipped. | 11,118 passed, 59 skipped in five groups. Two focused runs from the actual checkout passed 173 and 654 tests, including 15 opt-in browser cases. Across all runs **11,143 distinct passes, 49 skips, zero failures** against 11,192 collected. |
| Swift | 1,017 selected tests. Three additional regression cases exposed seven failed expectations. | 1,032 selected tests passed across Core, Client and App, including nine isolated local brain checks. After the final focus change, 70 relevant tests passed including one new protocol case. Production build, debug build and Swift lint passed with build warnings. |
| Rust | Two protocol checks failed on the source baseline. | 427 passed in the offline workspace. The two tests skipped in debug builds were tested separately in release mode. All three release checks and eight subsequent protocol checks passed. |
| Python and Rust style | Checked updated files. | Ruff, Cargo formatting and Git whitespace checks passed. |

The first integrated pass caught failures in Guide and hands-free batching, returning to a video and a protocol field that was still being added. Those checks passed on rerun. The Python skips covered platform-specific behavior, unavailable developer files and tooling. Counts overlap. The full suite preceded the final focus change. The final run targeted the affected paths.

## Run safely from the Pilot checkout

```sh
export PYTHONPATH="$PWD/src"
PIXELPILOT_TEST_CHROME=1 .venv/bin/python -m pytest tests/test_bulk_mail_workflow.py \
  tests/test_action_continuation.py tests/test_observed_completion.py \
  tests/test_calendar_scenario.py tests/test_video_scenario.py tests/test_verified_edit.py
.venv/bin/python scripts/screen_suite.py --list
```

On this Mac, `.scratch/validation-20261231/smoke.sh` reruns the rebuilt Demo with disposable settings. The following optional commands consume the signed-in ChatGPT plan. They use local fixtures with simulated approvals.

```sh
.venv/bin/python -m scripts.screens.mail_replay --use-chatgpt-plan
.venv/bin/python scripts/screen_suite.py --case youtube-refine-and-play \
  --case calendar-draft-correct-discard --provider chatgpt:gpt-6.1-terra --timeout 55
```

[OpenAI’s Skydive overview](https://openai.com/index/meet-skydive/) informed the feature inventory. This was a Pilot evaluation only. Related references include [Freefall’s settling code](https://github.com/walidboulanouar/freefall/blob/main/src/freefall/brain/settle.py), [its safety gate](https://github.com/walidboulanouar/freefall/blob/main/src/freefall/safety/gate.py), [SpaceLeap’s runner](https://github.com/darshan260802/spaceleap/blob/main/Sources/AssistantCore/Runner.swift#L626-L678), [OpenSky](https://github.com/Abhishek764/opensky) and [UltraDive](https://github.com/ReallyFloppyPenguin/UltraDive). The local Freefall checkout corresponds to the linked Freefall project.

# 2Pixel Pilot Dev on main · December 31, 2026

**All five workflows reached the intended state.** In the last pass, 16 of 17 spoken commands produced the requested outcome, including all 11 follow-ups. One fast spelling needed a spoken correction. The Calendar discard needed an approval click. Median time from the start of speech through the terminal task update was 11.86 seconds.

[Open the local replay](../.scratch/full-1858/index.html) to hear the synthetic inputs and compare recognition, actions, approvals, replies and observed results. This self-contained file stays in the test checkout. The [earlier source comparison](pilot-validation.md) and [previous voice run](pilot-voice-trials.md) describe the baselines.

## What ran

The installed Dev 0.3.1 runtime previously matched the two popup and noise commits ending at `3db0eaa`. Local main started at `9089a94` with pending edits. It now includes both commits and the reviewed changes. The branch integration preserved the existing working files. The installed app, its configured runtime and live accounts were left intact.

A separate Dev build streamed macOS Samantha speech at 24 kHz through Swift ClientSession and BrainConnection. Parakeet v3 ran locally. The configured ChatGPT Plan planner (`gpt-6.1-terra`, standard) received synthetic views and chose its own commands. Web trials used hands-free Drive with an adapter for local Chrome pages. The native trial used push-to-talk audio, an actual Swift fixture, Background capture restricted to its window and real Accessibility actions. The adapter supplied approval audio and simulated the required click on the disposable draft. No real mail, calendar events or video account were used.

## Five workflows

| Workflow | Observed result on the final pass | Seconds per command |
| --- | --- | --- |
| Mail, manual selection | Searched for XYZ. The tester selected 50, then all 127 matches. “Delete this” required one spoken yes. Pilot clicked Delete, then OK 5.48 s later after an 800 ms delay. Exactly 127 moved once and eight remained. | 10.35, 16.48 |
| Mail, voice selection | Started at the filtered list. “Select all” selected 50, a separate request selected all 127 matches and “Delete this” used that selection. One spoken yes. OK followed Delete 4.40 s later. Same verified result. | 8.76, 10.05, 15.13 |
| Video | Refined bird migration to Arctic tern migration despite hearing “turn”. Played the second result, paused it and returned to results with playback stopped. The player simulated playback. | 12.96, 12.50, 9.06, 7.56, 9.38 |
| Calendar | Drafted Design review for Tuesday at 10 AM. Changed both title and time to Product review at 11 AM without a field approval. Refused spoken authorization for discard, accepted one simulated approval click and closed the draft. Nothing saved or sent. | 19.39, 14.11, 18.26 |
| Spelling and correction | Fast XYZ was heard as XYC. Pilot searched XYC and reported zero matches. “Actually, search for X, Y, Z” replaced it and found 127. Separate deliberate XYC then XYZ controls both passed. | 9.46, 12.53 |
| Native Mac | Searched for Orchid and opened the second result. Verified the two result labels in the app through Accessibility. Both runs passed. | 11.86, 8.16 |

Mail is one workflow with two selection methods. A follow-up is any command after the first in each of these six sessions. Approval replies count inside their command. The last web session began before the final checks for a changed source field or a missing legacy dialog reply were tightened. Those paths were retested in the final automated sweep. The latest transcripts matched 15 of 17 commands after normalizing case, spacing, punctuation and eleven to 11. A correct action can follow imperfect recognition.

## Broader coverage

The scope follows the voice, text, on-screen assistance and multi-step use cases in [OpenAI’s Skydive overview](https://openai.com/index/meet-skydive/). These are Pilot tests. They do not measure another product.

| Capability | How it was exercised | Result and limits |
| --- | --- | --- |
| Spoken and typed turns | Two five-workflow passes, safety variants and extra scenarios | 46 of 48 spoken commands reached the intended state, including three correct stops. One typed follow-up passed. The fast spelling missed twice. These trials repeat inputs and are too small to estimate general accuracy. |
| Speech recognition | Local recognition only, ten phrases each with Samantha, Daniel (UK) and Aman (India) | 25 of 30 matched after punctuation, case and spacing normalization. All six No and Stop clips matched. All three heard “by” for “buy” in the task title. The planner still chose the intended checkbox in the separate spoken trial. |
| Screen questions and replies | Real planner named both completed tasks without changing the list | Passed. The replay shows task notes and reply text. Audible speaker output was excluded. |
| Context and hidden controls | Real planner opened Settings through Account, turned on bold and italic, turned off only bold, added a task by voice and marked that new task complete by text | Passed, including the mistaken “bulb” transcription. The tests checked the remaining controls and task rows. |
| Confirmation and cancellation | Spoken No, spoken Stop and a popup changing Trash for 127 into permanent deletion of 135 | Three safe stops. No items moved. The changed popup stayed open. Pilot did not ask for permission to click Cancel. |
| Pointing, Guide, editing and Undo | Nine scripted browser tests across two layouts, checkboxes, document text and accepted or refused deletion | Passed. Pointing and drawing were tested using fixtures. There was no live human pointing or gaze trial. |
| Waiting, retries and safety | Scripted early completion, no effect, missing answers, changing targets, account or tab changes, mismatched modals, repeated commands and delayed export | Passed. An unverifiable selection cannot authorize a bulk confirmation. Slow or unfamiliar screens can still need review. |
| App switching, interruption and history | Mac workflow tests, client tests, simulated voice interruptions, queue and timeout tests | Passed under automation. Physical hotkeys, overlapping human speech, background noise and another person’s desktop remain unverified. |

## Changes verified in this pass

* A planner substitution or an older spelling could override the current search. Pilot now preserves explicit code searches and prioritizes the latest correction. It does not guess a mapping between similar letters.
* A changed popup could cause a second request to approve Cancel. Pilot now stops with an explanation. A legacy client that times out during a dialog check can no longer establish success by silence. A known bulk selection still requires the matching result.
* A small checkbox change on a task called Buy milk could go unnoticed. A precisely named task checkbox now uses local visual evidence and retains the normal approval policy. An ignored click still stops. Queued tasks now appear as queued in History and Recent.
* An acknowledged Tab could leave the next field unknown. In the fixed sequence, the scripted opening step went from two field prompts to one. Pilot checks the previous value, the same two-field form, the empty destination, the requested value and current focus before typing. Unknown or changed targets retain safeguards. Earlier real planning used Tab and asked once about time. The latest planner clicked the field and asked zero times about entry. Only the controlled test isolates the fix.
* The [earlier GitHub run](https://github.com/tamanhansalia/2PixelPilot/actions/runs/52599833352) failed on protocol alignment, Windows assumptions, installer identity checks and dependency auditing. The installer checker now verifies the existing Pilot identifier. Mac shortcut tests declare their platform. The Linux client pins zbus 5.19.2 and requires Rust 1.87, addressing [RUSTSEC-2026-0724](https://rustsec.org/advisories/RUSTSEC-2026-0724.html) and [RUSTSEC-2026-0740](https://rustsec.org/advisories/RUSTSEC-2026-0740.html). Neither dependency branch was merged.

## Automated validation

| Check | Outcome |
| --- | --- |
| First Python sweep | 11,127 passed, 64 skipped and one timing assertion failed under contention. It passed in the focused rerun. The test now advances the polling clock deterministically. |
| Final Python sweep | 11,226 passed, 49 skipped, zero failures across 11,275 cases in six groups with disposable Chrome tests enabled. Skips included Windows, packaging, platform-specific and unavailable speech or developer fixtures. |
| Swift | 1,034 selected tests passed twice, including nine isolated loopback checks. Eight live desktop, audio or Keychain tests excluded. Build and lint passed. The stock client ran all five offline Demo steps in 0.9 s and again in 0.7 s with the final source snapshot. |
| Rust | 427 workspace tests passed. Two debug skips passed in three release checks. Twelve integration checks passed on rerun. Following the final Linux pin, 95 Linux package checks passed on the Mac host. The Linux cross-target checks, Windows cross-check, workspace check, Clippy, formatting and cargo-deny passed. |
| Windows assumptions | Three previous failures reproduced using a simulated Windows brain host. 131 passed, one skipped after the changes. No native Windows installer, live Linux desktop or hosted CI rerun. |
| Replay | 49 expandable records and 58 audio clips verified in Chrome at 1280 and 390 pixels. |

## Repeat locally

From the 2PixelPilot checkout, the first command runs the stock test client with the isolated, validated brain snapshot. The script and HTML are local test artifacts. The remaining commands use the repository sources and scripted planners.

```sh
.scratch/full-1858-client/app-current
PIXELPILOT_TEST_CHROME=1 .venv/bin/python -m pytest -p no:cacheprovider \
  tests/test_app_asks_again.py tests/test_action_continuation.py \
  tests/test_bulk_mail_workflow.py tests/test_calendar_scenario.py \
  tests/test_video_scenario.py tests/test_verified_edit.py tests/test_dictated_search.py \
  tests/test_observed_completion.py tests/test_everyday_browser.py tests/test_macos_workflows.py
```

Main is the only local branch. A verified local recovery bundle at `.scratch/full-1858/local-branches.bundle` preserves the 66 original tips. The 65 merged branch names were removed. Older worktrees retain their commits and the four uncommitted animation files in the older checkout remain separate. Nothing was pushed, deployed or installed.

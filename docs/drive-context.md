# Following a result across scrolls in Drive

Review and implementation, 26 December 2026

A user sees an Interstellar trailer, scrolls down, then asks for the video they saw earlier. Success means returning to the correct result, selecting it on a fresh screen and observing the requested video playing. A plausible answer or a completed scroll alone does not count.

## Why the original behavior broke down

- The instant command grammar accepted “scroll down” but missed “scroll it”. Some short descriptions such as “open the Interstellar video” could go to the app or folder launcher.
- The session remembered a scroll delta briefly to support “again”. Its task summaries contained no evidence that a particular title had been visible. A manual scroll made no task at all.
- The default planner request includes one current image. The frame ring for settling actions rotates after eight frames by default, including heartbeats. Reusing the Codex process reduces startup latency but does not supply older observations to a new task.

## What the research supports

OpenAI describes [Skydive](https://openai.com/index/meet-skydive/) as a continuous desktop session with speech and typing. Its published comparison names GPT-6.1 Terra and describes beginning work while a user is still speaking. It does not specify an algorithm for recalling an earlier video card. The changes here use the existing ChatGPT plan and leave the selected model alone.

[PAL-UI](https://arxiv.org/abs/2510.00413) identifies a weakness in relying only on summaries when visual details become relevant later. [Choi and colleagues](https://arxiv.org/abs/2606.14106) found that adding whole earlier screens can also make agents place actions incorrectly. The design here retrieves a small amount of information tied to a scroll, then asks the planner to locate the item anew. This implementation uses title matches, not the image retrieval systems evaluated in those papers.

## Implemented behavior

| Situation | Response |
| --- | --- |
| “Scroll it” | Uses a recent direction and distance within 15 seconds, otherwise scrolls down. For a manual gesture only the direction is known, so the default distance is used. |
| “Scroll it up a bit” | Runs a small upward scroll through the existing action checks. |
| “Scroll back” | Reverses the most recent scroll within 15 seconds. |
| “Open that Interstellar video above” | Checks the named title against recent views. An explicit direction takes priority. |
| “Play the Interstellar trailer I saw earlier” | A matching earlier title suggests the reverse of the scroll that moved it away. |
| An unnamed video with no established subject, or multiple matching titles in the current view | Ask which item the user means. A short title can answer a clarification. |
| “Forget this page” | Clears temporary scroll context without erasing saved tasks. |

The app uses the existing input tap and coalesces manual wheel events. It ignores its own tagged events. A scroll must be followed by a changed frame. The old view is taken from the existing frame ring. [Apple Vision](https://developer.apple.com/documentation/vision/vnrecognizetextrequest) reads text locally on a worker. The result is reduced to in-memory word fingerprints for matching. They are neither a transcript nor a cryptographic privacy boundary. The planner receives a match signal and a suggested direction, with its normal current screen. No coordinates, image or OCR text from the earlier view are added to its prompt.

Context is limited to six recent scrolls within 90 seconds. It requires an app-owned Drive session, consent, the ChatGPT plan, a known front app and Memory enabled. Stop, a reported app change, a capture hold, disabling Memory and leaving Drive clear the temporary context. The guard rejects a click emitted in the same batch as a return scroll. If a name matched the earlier view, the title must be visible again before the guarded click. The existing checks for action approval and fresh input remain in place.

## Evaluation

The offline tests in `tests/test_scroll_context.py` use fake model output and simulated frames. The adversarial case deliberately sends a scroll, a click at an obsolete location and a success claim in one response. The simulated client receives only the scroll, then a click from the next screen. The Mac test in `InputTapStartTests.swift` uses generated input events and checks direction, momentum and filtering of 2PixelPilot’s own events.

Separate local runs exercised the signed-in Terra Fast planner and a simulated video list. The client accepted only a click inside the Interstellar card after it returned into view. It then rendered a playback screen for verification. The matching title was absent on the lower page. No live site, real desktop input, video playback, or physical microphone was used.

| Trial | Observed outcome |
| --- | --- |
| Typed “scroll it”, then a request with “upper side” | Returned upward, selected the correct card and verified the playback view |
| Simulated manual scroll followed by “Play the Interstellar trailer I saw earlier” | Recovered the direction without an explicit “up” |
| Generated audio for “scroll it”, a named follow-up and “stop” | Both phrases were recognized, the right card opened and listening ended |
| Simulated manual scroll and generated speech without a direction | Matched the earlier title during planning, scrolled up, selected the right card and verified playback |

The multi-step replays took about 7–11 seconds from sending the follow-up text or finishing audio delivery to the simulated task completing. They are individual observations under varying machine load. They do not measure live website latency or establish parity with Skydive.

## Remaining gaps

A title must be readable for strong matching. Poster art without a title, speech recognition errors, repeated names, very fast movement and dynamic feeds can still require clarification. A reported app change resets the context, but the frontmost app alone cannot identify every browser tab. Manual direction is sampled and cannot reconstruct the exact scroll distance. The text recognition path is macOS-specific. The most useful next evaluation would cover different browser layouts, tiny captions, unrelated tabs in one browser and similar thumbnails while measuring wrong clicks separately from speed.

# Following a search with an action

See the [December 31 main validation](pilot-main-validation.md) for the five voice workflows, delayed dialogs, multi-page selections and replay instructions.

In Drive or Background, choose the ChatGPT plan and turn on Memory for follow-ups. Try “Search for NSE.” Once the filtered list appears, try “Select all and delete it.” Review the filter, the highlighted control and the selected rows before you approve. In a real mailbox, try the selection by itself first and cancel if the scope looks wrong.

## What stopped the original requests

In the Background session reviewed on December 26, 2026, opening the web app incurred a ten-second wait. One earlier transcript ended in C instead of E. For the corrected request the client acknowledged a click and three typed characters. The prompt for Return expired. Those acknowledgments gave no evidence that search results appeared. Both follow-ups expired waiting for approval before their first click. The log showed no deletion command reaching the client in either follow-up.

The old Mac default gave the user three seconds to respond, even though the server kept the request open for up to a minute. Hiding the companion could also hide the decision. The records establish the timeouts, but do not establish whether the user saw the prompts.

## How a follow-up works

| Stage | Behavior and limits |
| --- | --- |
| Speech | Spoken initials such as “N S E” give the planner a spelling hint. Quoted searches keep the user's wording. A misheard letter still needs correction. |
| A request cut off by a pause | In English, a phrase that arrives with no full stop and ends on a word no request ends on ("I want to search the song and the name is", "search for") waits up to 1.5 seconds and is joined to what follows. With nothing more said it goes as it is. After "except", "without", "unless", "don't" and "saying" it waits even with a full stop, because the speech model writes one there; and a request that ends on one of the first four never runs without its other half. "And tell him I will be late", said within 1.5 seconds while no step has run, is planned together with the request before it. Any other request starts at once. "Stop" still stops. |
| Busy session | What is said during a task waits (up to three requests, in the order said) and starts by itself when the task ends, as if said then. A stop, or a task that ended as stopped, clears the line. |
| A correction during a task | In English, "no, the blue one", "wait, use my work email", "not that button, the one below", "I meant the second one" or "... instead" stops the planner's remaining steps and starts the request again at once as "request. Correction: words". The planner is told which steps ran and which one went out without an answer, and a send that ran is asked about before it is repeated. It declines an open question. It also counts for 15 seconds after the task was stopped. "Wait" and "don't send it" stop the task and keep listening. Instant commands, task lists and Live's own actions are not changed this way: there the words wait in line. |
| A long request | Up to 60 seconds is written down whole. Of a longer one nothing runs; the app asks for it in parts. |
| Remarks | A phrase made only of praise, surprise or swearing ("Okay, nice.") starts no task, unless the last task ended on a question to the user. |
| Context | With Memory enabled, the planner gets recent task history plus up to four short progress records for two minutes in the same app, display and mode. They distinguish commands the client acknowledged from steps whose approval expired or was declined. A new search supersedes earlier search progress. |
| Search | The planner checks the current app's results, including an empty result. A filled search field or suggestions alone cannot establish the selection scope. After an interrupted search, an unchanged view blocks bulk changes and the planner can ask for clarification. |
| Selection | For recognized bulk deletion requests, the planner should respect the current selection. A fresh selection stays on the visible page unless the user requests all matches. A manually expanded selection is checked against the current view. It must inspect another view between actions. A changed app, moved target or substantial screen change during approval can stop input. |
| Approval | The Mac prompt remains visible when the companion is hidden. Countdown defaults to 20 seconds, with a range of 1–60. Existing choices are preserved. Hands-free allows at least 20 seconds with the bundled server. Some approvals require a physical click. An expired prompt cancels that step. With `confirm_auto_s` set in the user's config file (off by default), a step of the user's own Drive or Background task that can be taken back instead goes ahead when that many seconds pass with no answer: a click, a selection with Shift or Cmd held, a delete key, or a draft typed into a named text field. The card then reads "Continues in N s" and a no still stops it. A step that sends, posts, pays, signs, logs in, takes a secret or deletes for good, and any step the safety check always asks about or could not read, keeps waiting for a yes. |
| What a click lands on | Drive on the full screen has no element table, so the offline safety check used to judge every click by the request's words and asked at each one. Now, before such a line asks, the Mac app is asked what a click at that point lands on (one hit test of the app in front, a few milliseconds, not a read of the whole window). A checkbox, a radio button, or a text field and what is typed into it, passes. A button, link or menu item still asks, and the prompt names it (button "Delete"). Return runs without asking only in a one-line field whose name starts with "Search", during a request that looks something up: it says search, or it plays or shows something, or it is a short answer to the app's own question about one. A request that sends, pays, signs in or deletes always asks. The field this task clicked is also known while suggestions or a preview move beside it, once the app names the same text field at every look for 0.7 seconds. Anything the app cannot name asks as before: no answer within a second, a row or plain text, a group between the text and its button, another app's window or the Dock on top at that point, a screen that changed meanwhile, Accessibility not granted, an older app that cannot answer one point. Checked on December 28 in Chrome on a mock inbox: 2 to 6 ms a lookup, the same answers on three repeats (the row and select-all checkboxes, the search field, Compose and star buttons), also with 2PixelPilot's own overlay above the page. Not yet checked on a real mailbox. A click that runs without a question gets the same look, for 0.1 seconds at most, and asks when the button sends, pays, deletes, allows or cannot be undone (`safety/named_click.py`); a link that opens a page, a row, a checkbox and anything unnamed runs. After a click on a list row, a delete key asks once, like Move to Trash or Move to Bin. |
| A reply where an action was asked for | When the request asks for an action ("play this song", "click the first result"), nothing has run yet, and the planner's first line only tells the user to do it themselves, says it cannot, or asks for a copy of the content, that line is not shown. The turn is planned once more in a new conversation with one added rule: press the control the user would press. A second such reply is shown as it is. Questions, replies that ask something back, and Guide are unchanged. A reminder inside the same conversation did not change the answer in tests (0 of 8); the new conversation did (20 of 20 with the earlier prompt and a memory full of such replies). |
| Result | The planner checks the screen again. A timeout after an acknowledged step warns that part of the task may have run. Inspect the current state before retrying. |

The progress records keep action categories and recognized selection counts and scope in memory. They exclude typed values, coordinates and screenshots. A temporary image fingerprint detects identical views after an interruption. Stop, “forget this page,” a privacy hold, changing apps or display, switching modes and disabling Memory clear this extra context. Existing task history and the screen shared with the chosen model follow their own settings.

## Hidden controls and draft edits on macOS

In Drive and Background, the app uses the current window to interpret ambiguous requests. With a planner available, “open settings” or “click that” can go to the model even when the Mac supplies a pointer location. An explicit shortcut, known app, web address or standard Mac folder can still run locally. Quote literal text when dictating a phrase such as `type "it again"`.

When the planner knows the active app, it can focus a field and type in one step. It must look again before clicking another target or submitting a message it just edited. A frozen capture stops the next turn. The model receives the updated app name on each turn. Live also checks a saved target against the current view and looks it up again if the screen changed.

“Refresh this message” in a draft means rewrite the text in place. If the recipient or intended message is unclear, the model should ask. Confirmations follow the user's settings. A screen or app change during a send approval can invalidate that approval. If a send is uncertain, check the conversation before requesting another send.

### Repeating the workflow checks

The offline tests use scripted responses, generated frames and simulated speech transcripts. Run them from the repository root.

```sh
.venv/bin/python -m pytest tests/test_macos_workflows.py
```

The screen suite uses a separate Chrome profile and local mock pages. Its default planner uses the signed-in ChatGPT plan and consumes model usage. The simulated client approves requests within those pages. No message leaves the test mailbox.

```sh
.venv/bin/python scripts/screen_suite.py --case account-settings --case avatar-preferences --case mail-polish-send
```

The first two cases hide settings behind a username or avatar in different positions. The mail case checks for an unsent draft before it asks for a rewrite, then checks for one revised reply in the intended thread. Use `--no-ax` to test with screenshots alone, or `--list` to see the other cases without calling a model.

## Speed and accuracy

The ChatGPT planner processes one batch of commands per view without waiting for trailing text. After opening a destination or submitting a search, the planner can inspect the new screen in place of an unnecessary long wait. Explicit requests to wait are preserved. A verification turn can reuse a completed screen-settling check if no action or new screen change has occurred.

With the ChatGPT plan in Drive or Background on the full screen, the planner's turn is opened while you are still asking: when you begin to talk, and when you type the first character of a request. That turn gets the planner's fixed instructions and nothing else (no screenshot, none of your words, no memory), and waits; your request is then answered in it. On mock mail and task screens with the real Terra Fast planner, 12 runs each, the first action came after a median 1.4 s with a three-second head start and 3.0 s without one; with a head start of one to two seconds, about 2 s. It costs one short model call for a request that had no open turn. A turn nobody used (you stopped typing, or the open microphone heard the room) doubles the pause before the next one, from one minute up to ten. `codex_prime = false` turns it off.

Low-effort Fast mode gives the model 15 seconds for its first batch, then up to 45 seconds on a single recovery attempt if that turn issued no commands. These are model-response limits. A task can involve multiple turns, approvals and page loads.

### Local replay on December 26

The real Terra Fast planner received simulated mailbox images over the app protocol. The fixture served two matches and unrelated messages. For voice, Parakeet v3 transcribed generated speech including two approvals. The fixture alone handled clicks and reported results.

| Input | Search | Select and move to Trash |
| --- | ---: | ---: |
| Background, typed, simulated immediate approvals | 6.2 s | 8.8 s |
| Drive, generated speech, simulated spoken approvals | 8.4 s | 13.0 s |

Starting from results already on screen, Drive handled the typed follow-up in 6.5 seconds with simulated approvals. When the fixture completed the search manually after the Return approval expired, Drive selected the two matches once and finished in 54.8 seconds. About 49 seconds passed between selection and the next click while waiting for the planner.

These are single successful trials. Earlier trials included a 46-second model delay and a timeout during verification. A separate replay expired the search approval and the planner asked to finish the search. Declining the second click left the test messages selected and unmoved.

The fixture does not exercise a real microphone, native event delivery or Gmail. The planner still interprets screen pixels. A changed view alone cannot prove which messages are selected, and apps can change lists without changing their toolbar. The extra checks recognize common English search and deletion wording. They do not cover every possible phrasing or guarantee an exact match. Keep confirmations enabled and review the scope.

For regression coverage, run `python -m pytest tests/test_drive_progress.py` with the project test dependencies. These automated tests use a fake planner and simulated screens. They require no mailbox or model account.

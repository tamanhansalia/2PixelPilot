# 2PixelPilot responsiveness plan and review

Reviewed the combined fork at `17ba8c2`. The goal was a quicker first action after warm-up, reliable push-to-talk from a cold start and accurate permission feedback. The model picker, Fast setting, Live provider, action confirmations and stop controls remain available.

## Implementation

| Step | Finding | Change and acceptance check |
| --- | --- | --- |
| 1. Measure the delay | The Codex server stayed open, but each new planner ran two CLI probes to construct the same command line. | Count feature checks, MCP queries, processes and planner threads across 20 dry runs. Measure from typed submission to the first command. |
| 2. Reuse the verified connection | Warm-up and the first request could repeat discovery concurrently. | Share startup within an accepted session for the selected Codex binary and working directory. Repeat checks when the process closes. Keep timing, model settings and ephemeral threads separate for each task. |
| 3. Handle voice startup | The microphone could open while the session was connecting. Early audio could be lost and release could show Thinking. | Show a waiting state. Open the mic only if the request is still active after connection, disclosure and permission checks. Early release, Stop, failure or replacement cancels the request. Disconnect and emergency stop discard partial speech. |
| 4. Align readiness | The CLI could say Screen Recording was missing while the app was receiving frames. | Use the app's recorded evidence of recent frames alongside macOS preflight. Test missing and malformed evidence. Keep typed requests available without microphone access. |
| 5. Check the whole fork | Broader tests found stale examples, a repeated text scan and Mac compatibility issues. | Correct the streamed name and typing events, retain the original Freefall benchmark attribution, avoid redundant scans of identical ASCII readings, reject empty installer downloads, and test current VoiceOver labels and speech completion. |

## Offline timing

The same Mac, interpreter, Codex stub and synthetic screens were used for both runs. Each run started one server, completed warm-up, then sent 20 sequential typed tasks over a local socket. The first command was timed before the simulated client acknowledged it.

| Measure | Original | Updated |
| --- | ---: | ---: |
| Median time to first command | 65.95 ms | 2.16 ms |
| 95th percentile | 75.95 ms | 2.84 ms |
| Feature checks | 21 | 1 |
| MCP discovery queries | 21 | 1 |
| App servers | 1 | 1 |
| Ephemeral planner threads | 20 | 20 |

Run the repeatable check from the repository root with the development dependencies installed.

```sh
.venv/bin/python -m pytest -s tests/test_provider_warm.py::test_warm_and_separate_tasks_share_discovery_but_never_turns
```

The test asserts command counts, successful tasks, thread isolation and the selected model and tier. Timing varies with system load. The stub excludes actual speech recognition, screen capture, model inference, network delays and the target app's response. These figures cannot establish parity with Skydive.

## Regression checks

The final run used macOS 27.3 and Python 3.12. The Python suite ran in four groups with separate temporary home directories. The release build ran in an isolated checkout. Its ad hoc signature and property list passed verification. It was never installed or launched.

| Check | Passed | Skipped |
| --- | ---: | ---: |
| Python | 8,846 | 49 |
| Swift | 807 | 6 |
| Rust protocol and parser parity | 22 | 0 |
| Scripted simulator scenarios | 100 | 0 |

Skips include platform-specific tests, optional dependencies and files absent from this checkout, and opt-in tests that use the desktop or Keychain. The Swift release build still reports warnings about concurrency, deprecated APIs, a pattern in `Draw.swift` and Command Line Tools search paths. The checks below cover the same areas from the repository root.

```sh
.venv/bin/python -m pytest -p no:cacheprovider
app/scripts/test.sh --no-parallel
cargo test --locked --manifest-path clients/Cargo.toml -p pixelpilot-lines -p pixelpilot-protocol -p pixelpilot-client-core --test spec --test parity --test act_parity
.venv/bin/python scripts/latency_bench.py --baseline v0.3.1 --check
.venv/bin/python scripts/e2e_suite.py --backend sim --agent scripted --cases 100 --out "$(mktemp -d)" --check
```

## Next measurement

Use a disposable test app with synthetic content and an authorized account. Compare cold and warm runs separately on the same device, model, tier and connection. Record time from shortcut press to ready, speech release to transcript, transcript to first command, and first command to verified effect. Report median, 95th percentile, completion rate and interrupted tasks. Check that Stop prevents further input before trying a different model or enabling a faster tier.

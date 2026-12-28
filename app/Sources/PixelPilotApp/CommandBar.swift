import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// The command bar: the ask field as one narrow bar at the top centre of the
/// screen, in place of the whole box under the menu-bar icon. One row: the
/// mark, the request field, the mode (with Hands-free, History and Settings
/// in its menu) and the talk button. While a task runs the row shows its
/// current step and Stop. Anything that needs attention and the latest
/// answer drop under the row, on the same surface.
///
/// The system's own parts throughout: its glass or material surface
/// (`floatingSurface`), its text styles, its menu and its buttons, so the bar
/// follows light and dark, the accent colour, Reduce Transparency and
/// Increase Contrast like the rest of the app.
extension PopoverView {
    static let barWidth: CGFloat = 440
    static let barRow: CGFloat = 48
    /// Clear room around the bar inside its window: the shadow is drawn there.
    static let barMargin = EdgeInsets(top: 6, leading: 24, bottom: 30, trailing: 24)

    var bar: some View {
        VStack(alignment: .leading, spacing: 0) {
            Group {
                if let t = state.current { barTask(t) } else { barAsk }
            }
            .padding(.leading, 14)
            .padding(.trailing, 8)
            .frame(height: Self.barRow)
            if barHasCards {
                Divider()
                barCards.padding(.horizontal, 14).padding(.vertical, 12)
            }
        }
        .frame(width: Self.barWidth)
        .fixedSize(horizontal: false, vertical: true)
        .floatingSurface(RoundedRectangle(cornerRadius: Self.barRow / 2, style: .continuous), material: .regularMaterial)
        .padding(Self.barMargin)
        .tint(P.action)
        .onExitCommand(perform: close)
        .onAppear { askFocused = true }
    }

    // MARK: - The row

    /// The mark: the window is dragged by it, and it says what is shared.
    var barMark: some View {
        PilotMark(size: 18)
            .frame(width: 26, height: Self.barRow)
            .background(WindowDragHandle())
            .help(state.status == .connected ? state.sendingText : statusText.0)
    }

    var barPrompt: String {
        if state.listening { return "Listening…" }
        if state.status != .connected { return statusText.0 }
        return "Ask, or hold \(state.companion.talk.display) to talk"
    }

    private var barDraft: String { state.draft.trimmingCharacters(in: .whitespacesAndNewlines) }

    var barAsk: some View {
        HStack(spacing: 8) {
            barMark
            TextField(barPrompt, text: $state.draft)
                .textFieldStyle(.plain)
                .font(.title3)
                .focused($askFocused)
                .onSubmit { state.ask(state.draft) }
                .accessibilityLabel("Ask 2PixelPilot to do something")
            barMenu
            barTalk
        }
    }

    /// The mode, and behind it everything else the box had: Hands-free (or
    /// Live), History, Settings and Quit.
    var barMenu: some View {
        Menu {
            Picker("Mode", selection: modeChoice) {
                ForEach(InputMode.allCases, id: \.self) { m in
                    Text(m == .drive && !state.driveConsent ? "Drive (off)" : m.title).tag(m)
                }
            }
            .pickerStyle(.inline)
            Divider()
            Toggle(state.offersHandsFree ? "Hands-free" : "Live",
                   isOn: Binding(get: { state.usualLiveOn }, set: { state.setLive($0) }))
            if state.offersLiveMode {
                Toggle("Live", isOn: Binding(get: { state.liveModeActive }, set: { state.setLiveMode($0) }))
            }
            Divider()
            Button("History…", action: openHistory).keyboardShortcut("y")
            Button("Settings…", action: openSettings).keyboardShortcut(",")
            Divider()
            Button("Quit \(AppIdentity.current.name)") { NSApp.terminate(nil) }.keyboardShortcut("q")
        } label: {
            Text(state.mode.title)
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .help(modeNote)
        .accessibilityLabel("Mode: \(state.mode.title). Hands-free, History and Settings")
    }

    /// Talk, or send once something is typed.
    var barTalk: some View {
        let typed = !barDraft.isEmpty
        return Button {
            if typed {
                state.ask(state.draft)
            } else if state.listening {
                state.stopListening()
            } else {
                state.startListening()
            }
        } label: {
            Image(systemName: typed ? "arrow.up" : state.listening ? "stop.fill" : "mic.fill")
                .font(.system(size: 13, weight: .semibold))
                .frame(width: 16, height: 16)
        }
        .buttonStyle(.borderedProminent)
        .buttonBorderShape(.circle)
        .controlSize(.large)
        .accessibilityLabel(typed ? "Send" : state.listening ? "Stop listening" : "Talk")
        .help(typed ? "Send" : "Talk: hold \(state.companion.talk.display)")
    }

    /// The running task: its current step, how long it has run, and Stop.
    func barTask(_ t: TaskRecord) -> some View {
        let step = t.steps.last { $0.status == .active || $0.status == .waiting }
        return TimelineView(.periodic(from: .now, by: 0.25)) { _ in
            HStack(spacing: 8) {
                barMark
                StepGlyph(status: step?.status ?? .active)
                Text(step?.text ?? t.title)
                    .font(.title3)
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .help(t.title)
                if step?.status == .waiting {
                    Text("in \(state.countdown) s").font(.callout.monospacedDigit()).foregroundStyle(P.holdText)
                } else {
                    Text(elapsed(t.duration)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                }
                Button(role: .destructive) { state.stop() } label: {
                    Image(systemName: "stop.fill")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(P.cutaway)
                        .frame(width: 16, height: 16)
                }
                .buttonStyle(.bordered)
                .buttonBorderShape(.circle)
                .controlSize(.large)
                .accessibilityLabel("Stop task")
                .help("Stop")
            }
            .accessibilityElement(children: .contain)
        }
    }

    // MARK: - Under the row

    /// Why Live or Hands-free is off again (a missing key, a closed session).
    private var barLiveError: String? { state.live ? nil : state.liveError }

    var barHasCards: Bool {
        hasNotices || barLiveError != nil || state.answer != nil || state.memoryNotice != nil
    }

    var barCards: some View {
        VStack(alignment: .leading, spacing: 10) {
            notices
            if let error = barLiveError {
                Notice(symbol: "exclamationmark.triangle.fill", tint: P.cutaway) {
                    Text(error).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
            if let a = state.answer { answerCard(a) }
            if let n = state.memoryNotice { memoryRow(n) }
        }
    }
}

/// Dragging here moves the window (the bar has no title bar to drag).
struct WindowDragHandle: NSViewRepresentable {
    final class Handle: NSView {
        override func mouseDown(with event: NSEvent) { window?.performDrag(with: event) }
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    }
    func makeNSView(context: Context) -> Handle { Handle() }
    func updateNSView(_ view: Handle, context: Context) {}
}

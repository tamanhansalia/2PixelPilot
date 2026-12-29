import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// The command pill: 2PixelPilot on screen as one small row at the top centre,
/// in place of the whole box under the menu-bar icon. The mark, the request
/// field, one round button (talk, send or stop), Settings and Close. While
/// 2PixelPilot works the row shows the current step. One thing that needs
/// attention and the latest answer drop under the row, on the same surface.
///
/// Hands-free lives here: a click on the Dock icon rises the pill up from the
/// Dock with the microphone on, and Close turns it off and glides the pill back
/// (CommandBarController, PillMotion.swift).
///
/// Its surface is the system's glass or material (`floatingSurface`) and its
/// colours follow light and dark, the accent colour, Reduce Transparency and
/// Increase Contrast like the rest of the app. The round buttons are drawn
/// here: the system's prominent button turns grey whenever another app is in
/// front, which is where the user is while the pill listens.
extension PopoverView {
    static let barWidth: CGFloat = 300
    static let barRow: CGFloat = 38
    /// Clear room around the pill inside its window: the shadow is drawn there.
    static let barMargin = EdgeInsets(top: 6, leading: 24, bottom: 30, trailing: 24)
    /// The mark's centre, from the pill's left and top edges.
    static let barMarkCenter = CGPoint(x: 19, y: barRow / 2)

    var bar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 0) {
                barMark
                    .scaleEffect(stage.scale)
                    .offset(x: (stage.markShift + Self.barMarkCenter.x) * stage.scale - Self.barMarkCenter.x)
                barRowContent
                    .opacity(stage.content)
                    .allowsHitTesting(stage.content > 0.9)
            }
            .frame(width: Self.barWidth, height: Self.barRow, alignment: .leading)
            .contextMenu { barOptions }
            if stage.cards, barHasCards {
                Divider()
                barCards.padding(.horizontal, 14).padding(.vertical, 9)
                    .transition(.opacity)
            }
        }
        .frame(width: Self.barWidth, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        // Resize the glass around the row. Scaling the native text field
        // and spinner each frame gives AppKit conflicting size constraints.
        .frame(width: stage.width * stage.scale, height: stage.cards ? nil : Self.barRow * stage.scale, alignment: .leading)
        .clipShape(Self.barShape)
        .floatingSurface(Self.barShape, material: .regularMaterial)
        .frame(width: Self.barWidth, alignment: .center)
        .padding(Self.barMargin)
        .tint(P.action)
        .onExitCommand(perform: close)
        .onAppear { askFocused = true }
    }

    private static var barShape: RoundedRectangle { RoundedRectangle(cornerRadius: barRow / 2, style: .continuous) }

    // MARK: - The row

    /// The mark: the window is dragged by it, and it says what is shared.
    var barMark: some View {
        PilotMark(size: 16)
            .frame(width: Self.barMarkCenter.x * 2, height: Self.barRow)
            .background(WindowDragHandle())
            .help(state.status == .connected ? state.sendingText : statusText.0)
    }

    var barRowContent: some View {
        HStack(spacing: 6) {
            HStack(spacing: 6) {
                if barWorking {
                    barStep
                } else {
                    TextField(barPrompt, text: $state.draft)
                        .textFieldStyle(.plain)
                        .font(.system(size: 13))
                        .focused($askFocused)
                        .onSubmit { state.ask(state.draft) }
                        .accessibilityLabel("Ask 2PixelPilot to do something")
                    if barHears { MicBars(model: state.overlay.model) }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            barTalk
            Button(action: openSettings) { Image(systemName: "gearshape") }
                .buttonStyle(PillIcon())
                .accessibilityLabel("Settings")
                .help("Settings. Right-click for the mode and History.")
            Button(action: close) { Image(systemName: "xmark") }
                .buttonStyle(PillIcon(size: 11, weight: .semibold))
                .accessibilityLabel(state.live ? "Close and stop listening" : "Close")
                .help(state.live ? "Stop listening and go back to the Dock" : "Back to the Dock")
        }
        .padding(.trailing, 6)
    }

    /// The microphone is open: Hands-free, Live or push to talk.
    private var barHears: Bool { state.listening || (state.live && state.liveRan) }

    var barPrompt: String {
        if barHears { return "Listening…" }
        if state.live { return "Starting…" }
        if state.status != .connected { return statusText.0 }
        return "Ask, or hold \(state.companion.talk.display)"
    }

    /// A request is being thought about, carried out, or waits for an answer.
    var barWorking: Bool {
        state.current != nil || (state.status == .connected && CommandBarController.busy(state.label))
    }

    /// What the row says while it works: the open question and the seconds
    /// left to answer it, else the task.
    func barNow(at t: Double = BuddyModel.now) -> (text: String, seconds: Int?) {
        if let c = state.overlay.model.confirm { return (c.step, Int(c.remaining(at: t).rounded(.up))) }
        return (state.current?.title ?? "\(state.label.word)…", nil)
    }

    /// The running task in place of the field, and the countdown while it
    /// waits for an answer.
    var barStep: some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { _ in
            let now = barNow()
            HStack(spacing: 6) {
                StepGlyph(status: now.seconds == nil ? .active : .waiting)
                Text(now.text)
                    .font(.system(size: 12))
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .help(state.current.map { "\($0.title) · \(elapsed($0.duration))" } ?? "")
                if let s = now.seconds {
                    Text("\(s) s").font(.system(size: 12).monospacedDigit()).foregroundStyle(P.holdText)
                }
            }
            .accessibilityElement(children: .combine)
        }
    }

    // MARK: - The round button

    enum BarAction: Equatable { case talk, send, stopListening, stopTask }

    /// What the round button does now.
    var barAction: BarAction {
        if barWorking { return .stopTask }
        if !state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return .send }
        return state.live || state.listening || state.talkPending ? .stopListening : .talk
    }

    func perform(_ action: BarAction) {
        switch action {
        case .stopTask: state.stop()
        case .send: state.ask(state.draft)
        case .stopListening where state.talkPending: state.cancelTalk()  // the microphone never opened
        case .stopListening: state.live ? state.setLive(false) : state.stopListening()
        case .talk where state.talksLive:
            state.talkLive()
            if state.live { state.returnFocus() }
        case .talk:
            // Hands-free where it is offered; once it has failed, push to talk still works.
            if state.offersHandsFree, state.liveError == nil || state.liveMode.usedLast {
                state.setLive(true)
                if state.live { state.returnFocus() }  // what is said is for the user's app
            } else {
                state.startListening()
            }
        }
    }

    var barTalk: some View {
        let action = barAction
        let (symbol, label) = switch action {
        case .talk: ("mic.fill", "Talk")
        case .send: ("arrow.up", "Send")
        case .stopListening: ("stop.fill", "Stop listening")
        case .stopTask: ("stop.fill", "Stop task")
        }
        return Button { perform(action) } label: { Image(systemName: symbol) }
            .buttonStyle(PillAction(fill: action == .stopTask ? P.cutaway : P.action))
            .accessibilityLabel(label)
            .help(action == .talk && state.talksLive ? "Talk with \(state.liveVoiceName)"
                : action == .talk ? "Talk, or hold \(state.companion.talk.display) from any app" : label)
    }

    /// Everything else the box had, on a right-click: the mode, Hands-free
    /// (or Live), History, Settings and Quit.
    @ViewBuilder var barOptions: some View {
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
        if state.lastAnswer != nil {
            Button("Show Last Answer") { state.showLastAnswer() }.disabled(!state.drawingOn)
            Button("Copy Last Answer") { state.copyLastAnswer() }
            Divider()
        }
        Button("History…", action: openHistory)
        Button("Settings…", action: openSettings)
        Divider()
        Button("Quit \(AppIdentity.current.name)") { NSApp.terminate(nil) }
    }

    // MARK: - Under the row

    /// Why Live or Hands-free is off again (a missing key, a closed session),
    /// unless the answer under the row already says so.
    private var barLiveError: String? { state.live || state.liveError == state.answer ? nil : state.liveError }

    var barHasCards: Bool {
        hasNotices || barLiveError != nil || state.answer != nil || state.memoryNotice != nil || barLastAnswer
    }

    /// The last written answer has a line under the row while the pill is at
    /// rest. Not while it listens or works: the pill stays small over the
    /// user's app then, and the right-click menu has it.
    var barLastAnswer: Bool {
        state.lastAnswer != nil && state.answer == nil && !state.live && !state.listening && !barWorking
    }

    var barCards: some View {
        VStack(alignment: .leading, spacing: 9) {
            barNotice
            if let a = state.answer { barAnswer(a) }
            if barLastAnswer { lastAnswerRow }
            if let n = state.memoryNotice { memoryRow(n) }
        }
        .font(.system(size: 12))
        .controlSize(.small)
    }

    /// The one thing that needs attention first, in one row; the next shows
    /// once it is dealt with.
    @ViewBuilder private var barNotice: some View {
        if let first = missing.first {
            barNotice("lock.shield", P.holdText, "Needs \(missing.map(\.title).joined(separator: " and "))") {
                Button("Allow…") { PermissionsModel.open(first.pane) }.accessibilityLabel("Allow \(first.title)")
            }
        } else if let note = state.brainNote, state.status != .connected {
            if case .unreachable = state.status {
                barNotice("exclamationmark.triangle.fill", P.cutaway, note) { Button("Retry") { state.connect() } }
            } else {
                barNotice(nil, P.ink2, note) { ProgressView().controlSize(.mini) }
            }
        } else if let offer = state.modelOffer {
            barNotice("exclamationmark.triangle.fill", P.holdText, offer.note) {
                Button(offer.title) { if !state.acceptModelOffer() { openSettings() } }
            }
            .onAppear { if state.chatgptSignIn == .unchecked { state.checkChatGPTPlan() } }
        } else if let error = barLiveError {
            let why = state.afterLiveFailed.map { "\(error.hasSuffix(".") ? error : error + ".") \($0)" } ?? error
            barNotice("exclamationmark.triangle.fill", P.cutaway, why) { barDismiss { state.liveError = nil } }
        } else if let note = state.talkMovedNote {
            barNotice("keyboard", P.holdText, note) { Button("OK") { state.talkMovedNote = nil } }
        } else if let note = state.shortcutNote {
            barNotice("keyboard", P.holdText, note) { Button("Change…", action: openSettings) }
        } else if let note = state.updateNote {
            barNotice("arrow.down.circle", P.accentText, note) {
                Button("Download…") { state.openUpdate() }
                barDismiss { state.updateNote = nil }
            }
        }
    }

    private func barNotice(_ symbol: String?, _ tint: Color, _ text: String,
                           @ViewBuilder _ buttons: () -> some View) -> some View {
        let mark = symbol.map { Image(systemName: $0).foregroundStyle(tint).accessibilityHidden(true) }
        // On one line with its button; a longer one gets the whole width and the button under it.
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 6) {
                mark
                Text(text).foregroundStyle(tint).lineLimit(1).fixedSize()
                Spacer(minLength: 0)
                buttons()
            }
            VStack(alignment: .trailing, spacing: 6) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    mark
                    Text(text).foregroundStyle(tint)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                HStack(spacing: 6) { buttons() }
            }
        }
        .accessibilityElement(children: .contain)
    }

    private func barDismiss(_ action: @escaping () -> Void) -> some View {
        Button(action: action) { Image(systemName: "xmark").foregroundStyle(P.ink2) }
            .buttonStyle(.borderless).accessibilityLabel("Dismiss")
    }

    /// The latest answer: copy it, type it into the field you were in, or put it away.
    private func barAnswer(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(text)
                .font(.system(size: 13))
                .lineSpacing(2)
                .lineLimit(9)  // as many words as the six lines of the wider box
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 6) {
                Button("Copy") { state.copyAnswer() }
                if !state.answerIsProblem {  // an error is for reading, never for typing into an app
                    Button("Insert") { state.insertAnswer() }
                        .help("Types the answer into the field you were in, through the safety checks, in the current mode.")
                } else {
                    Button("Copy a Report") { state.copyReport() }.help(DiagnosticReport.contents)
                }
                if let note = state.answerNote {
                    Text(note).font(.caption).foregroundStyle(.secondary).lineLimit(1).help(note)
                }
                Spacer(minLength: 0)
                Button("Done") { state.answer = nil }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(state.answerIsProblem ? "What happened" : "Answer")
    }
}

/// The pill's round button in colour, 26 pt.
private struct PillAction: ButtonStyle {
    var fill: Color
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12, weight: .semibold))
            .foregroundStyle(.white)
            .frame(width: 26, height: 26)
            .background(Circle().fill(fill))
            .opacity(configuration.isPressed ? 0.75 : 1)
            .contentShape(Circle())
    }
}

/// Settings and Close: a quiet symbol, 24 pt round, that lights up under the pointer.
private struct PillIcon: ButtonStyle {
    var size: CGFloat = 13
    var weight: Font.Weight = .regular
    func makeBody(configuration: Configuration) -> some View { Face(configuration: configuration, size: size, weight: weight) }

    private struct Face: View {
        let configuration: Configuration
        let size: CGFloat
        let weight: Font.Weight
        @ViewState private var inside = false
        var body: some View {
            configuration.label
                .font(.system(size: size, weight: weight))
                .foregroundStyle(inside ? .primary : .secondary)
                .frame(width: 24, height: 24)
                .background(Circle().fill(P.ink.opacity(configuration.isPressed ? 0.16 : inside ? 0.08 : 0)))
                .contentShape(Circle())
                .onHover { inside = $0 }
        }
    }
}

/// Four bars that follow the voice, so it is plain that the microphone is
/// open and hears. Only the level is watched: the overlay's model changes
/// with every frame.
private struct MicBars: View {
    let model: BuddyModel
    @ViewState private var level = 0.0
    private static let reach = [0.6, 1.0, 0.8, 0.5]

    var body: some View {
        HStack(spacing: 2) {
            ForEach(Self.reach.indices, id: \.self) { i in
                Capsule().fill(P.canopy).frame(width: 2.5, height: 4 + 11 * min(1, level * Self.reach[i]))
            }
        }
        .frame(width: 16, height: 16)
        .animation(Theme.Motion.reduce ? nil : .easeOut(duration: 0.1), value: level)
        .onReceive(model.$micLevel) { level = $0 }
        .accessibilityHidden(true)
    }
}

/// Dragging here moves the window (the pill has no title bar to drag).
struct WindowDragHandle: NSViewRepresentable {
    final class Handle: NSView {
        override func mouseDown(with event: NSEvent) { window?.performDrag(with: event) }
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    }
    func makeNSView(context: Context) -> Handle { Handle() }
    func updateNSView(_ view: Handle, context: Context) {}
}

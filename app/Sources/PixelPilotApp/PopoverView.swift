import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// Menu-bar popover, width 360. Top to bottom: the app and its status (with
/// the app menu), anything that needs attention, the request field, the two
/// controls (mode and Live), then what is happening and what happened.
/// Standard macOS controls throughout, tinted with the app's accent.
struct PopoverView: View {
    @ObservedObject var state: AppState
    var openSettings: () -> Void = {}
    var openHistory: () -> Void = {}
    /// The tallest the box may be on the screen it opens on
    /// (`CommandBox.maxHeight`); nil for previews and `--shot` renders.
    var maximumHeight: CGFloat?
    @ViewState private var activityHeight: CGFloat = 0
    /// The real app only: previews and layout tests have no permissions to ask for.
    var asksForPermissions = false
    /// The command pill (CommandBar.swift): one small row at the top centre
    /// of the screen, in place of the whole box.
    var compact = false
    /// How much of the pill shows while it opens and closes (PillMotion.swift).
    @ObservedObject var stage = PillStage()
    /// Closes the pill (its Close button, Esc).
    var close: () -> Void = {}
    /// Rechecked each second while the box is open; nil before the first check.
    @ViewState private var checkedMissing: [PermissionKind]?
    var missing: [PermissionKind] {
        asksForPermissions ? checkedMissing ?? PermissionKind.missing(state.currentPermissions()) : []
    }
    @FocusState var askFocused: Bool

    /// The controller for the popover or the floating window. AppKit places
    /// the popover from the view's size when the controller is attached, so
    /// the measured size is set first: a size that changed after placing
    /// pushed the box past the screen edge or under the menu bar (#854, #1007).
    func makeController() -> NSHostingController<PopoverView> {
        let host = NSHostingController(rootView: self)
        host.sizingOptions = [.preferredContentSize]
        host.view.setFrameSize(host.preferredContentSize)
        return host
    }

    var body: some View {
        Group {
            if compact { bar } else { box }
        }
        .task {
            while asksForPermissions, !Task.isCancelled {
                let now = PermissionKind.missing(state.currentPermissions())
                if now != checkedMissing { checkedMissing = now }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
    }

    /// Everything that needs attention, one row each.
    @ViewBuilder var notices: some View {
        if !missing.isEmpty { permissionNotice(missing) }
        if let note = state.brainNote, state.status != .connected { brainProblem(note) }
        if let offer = state.modelOffer { modelOffer(offer) }
        if let note = state.talkMovedNote ?? state.shortcutNote {
            shortcutNotice(note, dismissable: state.talkMovedNote != nil)
        }
        if let note = state.updateNote { updateNotice(note) }
    }

    /// The whole box, as the popover under the menu-bar icon.
    var box: some View {
        VStack(alignment: .leading, spacing: 0) {
            header.padding(.horizontal, 16).padding(.top, 14).padding(.bottom, 12)
            if state.status == .connected {
                sending.padding(.horizontal, 16).padding(.bottom, 12)
            }
            VStack(alignment: .leading, spacing: 8) { notices }
            .padding(.horizontal, 16)
            .padding(.bottom, hasNotices ? 12 : 0)
            askField.padding(.horizontal, 16)
            talkHint.padding(.horizontal, 16).padding(.top, 6)
            controls.padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 14)
            if maximumHeight != nil {
                // Its natural height until the screen runs out; then only the
                // answer, the steps and Recent scroll, and the controls stay.
                ScrollView {
                    activity.onGeometryChange(for: CGFloat.self, of: { $0.size.height }) { activityHeight = $0 }
                }
                .frame(idealHeight: activityHeight, maxHeight: activityHeight)
                .scrollBounceBehavior(.basedOnSize)
            } else {
                activity
            }
        }
        .frame(width: 360)
        .frame(maxHeight: maximumHeight)
        .fixedSize(horizontal: false, vertical: true)
        .background(P.surface.opacity(Theme.Accessibility.reduceTransparency ? 1 : 0))
        .tint(P.action)
    }

    var hasNotices: Bool {
        !missing.isEmpty || (state.brainNote != nil && state.status != .connected) || state.modelOffer != nil
            || state.talkMovedNote != nil || state.shortcutNote != nil || state.updateNote != nil
    }

    // MARK: - Header

    var header: some View {
        HStack(spacing: 10) {
            PilotMark(size: 20)
            VStack(alignment: .leading, spacing: 1) {
                Text(asksForPermissions ? AppIdentity.current.name : "2PixelPilot").font(.headline)
                HStack(spacing: 5) {
                    Circle().fill(statusText.1).frame(width: 7, height: 7)
                    Text(statusText.0).font(.caption).foregroundStyle(.secondary)
                }
                .accessibilityElement(children: .combine)
            }
            Spacer(minLength: 8)
            Menu {
                Button("Settings…", action: openSettings).keyboardShortcut(",")
                Button("History…", action: openHistory).keyboardShortcut("y")
                Divider()
                Button("Quit 2PixelPilot") { NSApp.terminate(nil) }.keyboardShortcut("q")
            } label: {
                Image(systemName: "ellipsis.circle").font(.system(size: 15))
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .accessibilityLabel("2PixelPilot menu")
        }
    }

    /// What streams, and to whom, while connected.
    var sending: some View {
        Label(state.sendingText, systemImage: "arrow.up.forward.circle")
            .font(.caption).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityElement(children: .combine)
    }

    var statusText: (String, Color) {
        switch state.status {
        case .off: return ("Not connected", P.ink3)
        case .connecting: return ("Connecting", P.hold)
        case .unreachable: return ("Not reachable", P.cutaway)
        case .connected:
            let s = state.menuBarActivity.displayLabel
            if s == .idle, !missing.isEmpty { return ("Needs permission", P.hold) }
            return s == .idle ? ("Ready", P.landed) : (s.word, s.dot)
        }
    }

    // MARK: - Notices

    /// What is still off, each with the button that opens its page and the drag window.
    func permissionNotice(_ kinds: [PermissionKind]) -> some View {
        Notice(symbol: "lock.shield", tint: P.holdText) {
            VStack(alignment: .leading, spacing: 6) {
                Text("\(AppIdentity.current.name) needs your permission to work.")
                ForEach(kinds, id: \.self) { k in
                    HStack(spacing: 8) {
                        Text(k.title).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Button("Allow…") { PermissionsModel.open(k.pane) }
                            .buttonStyle(.borderedProminent).controlSize(.small)
                            .accessibilityLabel("Allow \(k.title)")
                    }
                }
            }
        }
    }

    /// Why the brain is not there, in plain words, with a retry.
    func brainProblem(_ note: String) -> some View {
        let failed: Bool = { if case .unreachable = state.status { return true }; return false }()
        return Notice(symbol: failed ? "exclamationmark.triangle.fill" : nil, tint: P.cutaway) {
            HStack(alignment: .top, spacing: 8) {
                if !failed { ProgressView().controlSize(.mini) }
                Text(note).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                Spacer(minLength: 0)
                if failed { Button("Retry") { state.connect() }.controlSize(.small) }
            }
        }
        .accessibilityElement(children: .combine)
    }

    /// The selected model cannot do real work (the Demo model, or no key):
    /// say so plainly and offer one click to a model that can.
    func modelOffer(_ offer: ModelChoice.Offer) -> some View {
        Notice(symbol: "exclamationmark.triangle.fill", tint: P.hold) {
            VStack(alignment: .leading, spacing: 8) {
                Text(offer.note).fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    Button(offer.title) { if !state.acceptModelOffer() { openSettings() } }
                        .buttonStyle(.borderedProminent).controlSize(.small)
                    if offer.provider != nil {
                        Button("Other Models…") { openSettings() }.controlSize(.small)
                    }
                }
            }
        }
        .onAppear { if state.chatgptSignIn == .unchecked { state.checkChatGPTPlan() } }
    }

    /// The talk shortcut was changed for this Mac, or the chosen one is held
    /// by macOS or another app (also in Settings > General).
    func shortcutNotice(_ note: String, dismissable: Bool) -> some View {
        Notice(symbol: "keyboard", tint: P.holdText) {
            HStack(alignment: .top, spacing: 8) {
                Text(note).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if dismissable {
                    Button("OK") { state.talkMovedNote = nil }.controlSize(.small)
                } else {
                    Button("Change…") { openSettings() }.controlSize(.small)
                }
            }
        }
    }

    /// The opt-in daily check found a newer release: it only tells, the user downloads.
    func updateNotice(_ note: String) -> some View {
        Notice(symbol: "arrow.down.circle", tint: P.accentText) {
            HStack(alignment: .top, spacing: 8) {
                Text(note).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                Button("Later") { state.updateNote = nil }.controlSize(.small)
                Button("Download…") { state.openUpdate() }.buttonStyle(.borderedProminent).controlSize(.small)
            }
        }
        .accessibilityElement(children: .contain)
    }

    // MARK: - Ask

    var askField: some View {
        HStack(spacing: 8) {
            TextField("Ask 2PixelPilot to do something…", text: $state.draft)
                .textFieldStyle(.roundedBorder)
                .controlSize(.large)
                .focused($askFocused)
                .onSubmit { state.ask(state.draft) }
            Button { state.talkPending ? state.cancelTalk() : state.listening ? state.stopListening() : state.startListening() } label: {
                Image(systemName: state.talkPending ? "xmark" : state.listening ? "stop.fill" : "mic.fill").frame(width: 16)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .accessibilityLabel(state.talkPending ? "Cancel pending microphone" : state.listening ? "Stop listening" : "Talk")
            .help("Talk: hold \(state.companion.talk.display)")
        }
    }

    /// The talk shortcut, in words, right under the field (users asked for a
    /// shortcut that already existed), plus the instant commands.
    var talkHint: some View {
        HStack(spacing: 4) {
            Text("Hold \(state.companion.talk.display) to talk from any app")
            Spacer(minLength: 4)
            Text("Try \u{201C}scroll down\u{201D}").foregroundStyle(.tertiary)
                .help("Instant commands need no model: " + PixelPilot.instantExamples.joined(separator: ", "))
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Talk shortcut: hold \(state.companion.talk.words), from any app")
    }

    // MARK: - Mode and Live

    /// Mode and Live, as two rows of one group, like a System Settings list.
    var controls: some View {
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text("Mode")
                    Spacer(minLength: 8)
                    Picker("Mode", selection: modeChoice) {
                        ForEach(InputMode.allCases, id: \.self) { m in
                            Text(m == .drive && !state.driveConsent ? "Drive (off)" : m.title).tag(m)
                        }
                    }
                    .pickerStyle(.menu)
                    .labelsHidden()
                    .fixedSize()
                }
                Text(modeNote).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .animation(Theme.Motion.snappy, value: state.mode)
            }
            .padding(.horizontal, 12).padding(.vertical, 10)
            Divider().padding(.leading, 12)
            liveToggle.padding(.horizontal, 12).padding(.vertical, 10)
            if state.offersLiveMode {
                Divider().padding(.leading, 12)
                LiveModeRow(state: state).padding(.horizontal, 12).padding(.vertical, 10)
            }
        }
        .background(RoundedRectangle(cornerRadius: 10).fill(.quaternary.opacity(0.5)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(P.hairline, lineWidth: 0.5))
    }

    /// The mode, as a control sets it.
    var modeChoice: Binding<InputMode> {
        Binding(get: { state.mode }, set: { m in
            if m != .drive || state.driveConsent {
                state.mode = m
            } else {
                // Drive is its own opt-in: open the page with its switch.
                state.settingsPaneRequest = "privacy"
                openSettings()
            }
        })
    }

    var modeNote: String {
        BrainLaunch.provider(named: state.provider).scripted && state.mode != .guide
            ? "The Demo model always runs as a dry run (or Guide): it plans and clicks nothing."
            : state.mode.note
    }

    private var voiceHint: String {
        if state.offersHandsFree {
            if state.handsFree && !state.liveRan { return "Starting on-device speech…" }
            return state.handsFree
                ? "Listening. Say “stop” to finish."
                : "Speak without a wake word. On-device speech · ChatGPT plan"
        }
        return state.live ? (state.liveDetail ?? "Listening and watching") : "Talk while it watches and acts"
    }

    var liveToggle: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(state.offersHandsFree ? "Hands-free" : "Live")
                if !state.live, !state.liveMode.usedLast, let error = state.liveError {
                    // Why Live did not start or stopped (a missing key, a dead proxy, a closed session), kept after it switched off.
                    Text(error).font(.caption).foregroundStyle(P.cutaway)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                } else {
                    Text(voiceHint)
                        .font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer()
            Toggle(state.offersHandsFree ? "Hands-free Drive" : "Live mode", isOn: Binding(get: { state.usualLiveOn }, set: { state.setLive($0) }))
                .toggleStyle(.switch).controlSize(.small).labelsHidden()
        }
    }

    // MARK: - Activity

    private var activity: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let a = state.answer {
                Divider()
                answerCard(a).padding(16)
            } else if state.lastAnswer != nil {
                Divider()
                lastAnswerRow.padding(.horizontal, 16).padding(.vertical, 10)
            }
            if let n = state.memoryNotice {
                Divider()
                memoryRow(n).padding(.horizontal, 16).padding(.vertical, 10)
            }
            if let t = state.current {
                Divider()
                now(t).padding(16)
            }
            Divider()
            recent.padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 14)
        }
    }

    /// The latest answer in words: copy it, or type it into the field you were in.
    func answerCard(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                ListHeader(state.answerIsProblem ? "What Happened" : "Answer")
                Spacer()
                Button { state.answer = nil } label: { Image(systemName: "xmark") }
                    .buttonStyle(.borderless).controlSize(.small).accessibilityLabel("Dismiss")
            }
            Text(text).lineLimit(6).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 8) {
                Button("Copy") { state.copyAnswer() }.controlSize(.small)
                if !state.answerIsProblem {  // an error is for reading, never for typing into an app
                    Button("Insert") { state.insertAnswer() }.controlSize(.small)
                        .help("Types the answer into the field you were in, through the safety checks, in the current mode.")
                } else {
                    Button("Copy a Report") { state.copyReport() }.controlSize(.small)
                        .help(DiagnosticReport.contents)
                }
                Spacer()
                if let note = state.answerNote { Text(note).font(.caption).foregroundStyle(.secondary) }
            }
        }
    }

    /// The answer whose card has closed, in one line: on screen again, or copied.
    var lastAnswerRow: some View {
        HStack(spacing: 6) {
            Text("Last answer").foregroundStyle(.secondary).lineLimit(1).help(state.lastAnswer ?? "")
            Spacer(minLength: 0)
            Button("Show") { state.showLastAnswer() }
                .disabled(!state.drawingOn)
                .accessibilityLabel("Show the last answer")
            Button(state.lastAnswerCopied ? "Copied" : "Copy") { state.copyLastAnswer() }
                .accessibilityLabel(state.lastAnswerCopied ? "Copied the last answer" : "Copy the last answer")
        }
        .controlSize(.small)
        .accessibilityElement(children: .contain)
    }

    /// 2PixelPilot saved something about the user: what it is, and a way back.
    func memoryRow(_ n: Memories.Notice) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: "brain").foregroundStyle(.secondary).accessibilityHidden(true)
            Text(n.line).font(.callout).foregroundStyle(.secondary).lineLimit(3).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button("Undo") { state.undoMemory() }.controlSize(.small)
                .accessibilityHint("2PixelPilot forgets what it just saved")
            Button { state.memoryNotice = nil } label: { Image(systemName: "xmark").foregroundStyle(P.ink2) }
                .buttonStyle(.borderless).controlSize(.small).accessibilityLabel("Dismiss")
        }
    }

    func now(_ t: TaskRecord) -> some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { _ in
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 2) {
                        ListHeader("Now")
                        Text(t.title).font(.headline).lineLimit(1)
                    }
                    Spacer()
                    Text(elapsed(t.duration)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                    Button(role: .destructive) { state.stop() } label: {
                        Label { Text("Stop") } icon: { Image(systemName: "stop.fill").foregroundStyle(P.cutaway) }
                    }
                    .controlSize(.small)
                    .accessibilityLabel("Stop task")
                }
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(t.steps) { s in
                        stepRow(s).transition(.move(edge: .top).combined(with: .opacity))
                    }
                }
                .animation(Theme.Motion.soft, value: t.steps)
            }
        }
    }

    func stepRow(_ s: Step) -> some View {
        HStack(spacing: 8) {
            StepGlyph(status: s.status)
            Text(s.text).fontWeight(s.status == .active || s.status == .waiting ? .semibold : .regular)
                .foregroundStyle(s.status == .todo ? .tertiary : .primary).lineLimit(1)
            Spacer()
            if s.status == .waiting {
                Text("in \(state.countdown) s").font(.callout.monospacedDigit()).foregroundStyle(P.holdText)
            } else if s.totalMs > 0 {
                Text(String(format: "%.1f s", s.totalMs / 1000)).font(.callout.monospacedDigit()).foregroundStyle(.tertiary)
            }
        }
        .frame(height: 24)
        .accessibilityElement(children: .combine)
        .accessibilityValue("\(s.status.rawValue), \(String(format: "%.1f", s.totalMs / 1000)) seconds")
    }

    var recent: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                ListHeader("Recent")
                Spacer()
                Button("Show All", action: openHistory).buttonStyle(.borderless).font(.caption).foregroundStyle(P.accentText)
            }
            if state.recent.isEmpty {
                Text("Nothing yet. Ask for something above.").font(.callout).foregroundStyle(.secondary).frame(height: 26)
            }
            ForEach(state.recent) { t in
                HStack(spacing: 8) {
                    StepGlyph(status: t.landed ? .done : .failed)
                    Text(t.title).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text(formatDuration(t.duration)).font(.callout.monospacedDigit()).foregroundStyle(.tertiary)
                    Text(ago(t.started)).font(.caption).foregroundStyle(.tertiary).frame(width: 34, alignment: .trailing)
                }
                .frame(height: 26)
                .accessibilityElement(children: .combine)
            }
        }
    }

    func elapsed(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }

    func ago(_ d: Date) -> String {
        let s = Date().timeIntervalSince(d)
        if s < 3600 { return "\(max(1, Int(s / 60))) m" }
        if s < 86400 { return "\(Int(s / 3600)) h" }
        let f = DateFormatter()
        f.dateFormat = "EEE"
        return f.string(from: d)
    }
}

/// One attention row in the popover: a symbol, the words, and its buttons.
struct Notice<Content: View>: View {
    var symbol: String?
    var tint: Color
    @ViewBuilder var content: Content
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            if let symbol { Image(systemName: symbol).foregroundStyle(tint).accessibilityHidden(true) }
            content.frame(maxWidth: .infinity, alignment: .leading)
        }
        .font(.callout)
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(.quaternary.opacity(0.5)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(P.hairline, lineWidth: 0.5))
    }
}

/// A small list section title, as in a macOS sidebar.
struct ListHeader: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
    }
}

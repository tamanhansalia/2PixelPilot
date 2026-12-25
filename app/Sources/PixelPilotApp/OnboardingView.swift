import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// First run: three steps (Agent, Permissions, Voice), then an optional
/// practice run. PixelPilotCore `OnboardingFlow` holds the order and the gates.
/// 720 x 700, hidden title bar. The agent page and the voice page live in
/// OnboardingAgentStep.swift and OnboardingVoiceStep.swift.
///
/// Gates kept from before: nothing is captured or sent before the disclosure
/// is accepted for everyone who would receive data (`AppState.connect()`
/// still refuses on its own), Skip never passes the disclosure or the
/// permissions page, and the only thing that can send (a dry run on your own
/// screen) needs the consent at that moment. A first run that is closed or
/// relaunched resumes on the page it left (`OnboardingFlow.resume`).
struct OnboardingView: View {
    @ObservedObject var state: AppState
    @StateObject var perms = PermissionsModel()
    @StateObject var mic = MicrophonePermission()
    @StateObject var speech: SpeechModels
    @ViewState var flow: OnboardingFlow
    @ViewState var keyForm: OnboardingKeyForm
    @ViewState var manualOpen: Bool?
    @ViewState var apps: [String] = []
    @ViewState var guide: GuidePhase
    @ViewState var guideTask: Task<Void, Never>?
    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.colorScheme) var scheme
    @Environment(\.onboardingStatic) var isStatic
    @ScaledMetric(relativeTo: .largeTitle) var titleSize: CGFloat = 28
    @ScaledMetric(relativeTo: .title3) var subtitleSize: CGFloat = 15
    /// Screenshots only: Accessibility, Screen Recording, Microphone as shown.
    var previewGrants: [Bool]?
    var finish: () -> Void

    static let size = CGSize(width: 880, height: 700)
    static let sidebarWidth: CGFloat = 220
    /// The practice stage's height (PracticeStage coordinates).
    static let practiceHeight: CGFloat = 168

    init(state: AppState, flow: OnboardingFlow = OnboardingFlow(), guide: GuidePhase = .idle,
         previewGrants: [Bool]? = nil, speechPreview: SpeechInstall? = nil, keyCheck: KeyCheckPhase = .idle,
         manualOpen: Bool? = nil, finish: @escaping () -> Void = {}) {
        self.state = state
        _flow = State(initialValue: flow)
        _guide = State(initialValue: guide)
        _speech = StateObject(wrappedValue: SpeechModels(preview: speechPreview))
        _keyForm = State(initialValue: OnboardingKeyForm(phase: keyCheck))
        _manualOpen = State(initialValue: manualOpen)
        self.previewGrants = previewGrants
        self.finish = finish
    }

    var facts: OnboardingFlow.Facts {
        OnboardingFlow.Facts(consentCovered: state.disclosureAccepted, permissionsGranted: grantedCount == 3)
    }

    var body: some View {
        ZStack {
            OB.surface
            stepPage
                .id(flow.step)
                .transition(pageTransition)
        }
        .frame(width: Self.size.width, height: Self.size.height)
        .tint(OB.action)
        .ignoresSafeArea()
        .onAppear {
            perms.poll()
            mic.refresh()
            apps = SettingsView.appChoices(state.privateApp)
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
            if !isStatic { remember(flow.step) }
        }
        .onDisappear {
            perms.stopPolling()
            guideTask?.cancel()
            state.testVoice?.stop()
        }
        .onChange(of: flow.step) { _, step in if !isStatic { remember(step) } }
        // Back from System Settings: pick up a switch turned on there.
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            mic.refresh()
            perms.refresh()
        }
    }

    /// A first run resumes here after a relaunch (Run onboarding again starts over).
    func remember(_ step: OnboardingStep) {
        if !state.onboarded { state.onboardingResumeStep = step.key }
    }

    var pageTransition: AnyTransition {
        reduceMotion ? .opacity
            : .asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity),
                          removal: .move(edge: .leading).combined(with: .opacity))
    }

    var pageAnimation: Animation {
        reduceMotion ? .easeOut(duration: 0.15) : .spring(response: 0.5, dampingFraction: 0.88)
    }

    // MARK: - Moves

    func move(_ change: (inout OnboardingFlow) -> Bool) {
        var f = flow
        guard change(&f) else { return }
        if f.finished { complete(); return }
        withAnimation(pageAnimation) { flow = f }
    }

    func primary() {
        if flow.step == .share { state.acceptDisclosure() }
        move { $0.next(facts) }
    }

    func complete() {
        guideTask?.cancel()
        state.testVoice?.stop()
        state.onboarded = true
        state.onboardingResumeStep = nil
        finish()
    }

    var primaryTitle: String {
        switch flow.step {
        case .share: return "I Understand"
        case .practice: return "Done"
        default: return "Continue"
        }
    }

    var primaryEnabled: Bool {
        switch flow.step {
        case .share: return !(state.captureMode == .app && state.sharedApp == nil)
        case .practice: return flow.canFinish(facts)
        default: return true
        }
    }

    var primaryHint: String {
        switch flow.step {
        case .share: return "Agrees to what is sent and to whom, then goes on. Nothing is sent before this."
        case .practice: return "Finishes setup. You can change all of this in Settings."
        case .permissions: return "Goes to Voice"
        default:
            var f = flow
            return f.next(facts) ? "Goes to \(f.step.name)" : "Goes to the next step"
        }
    }

    // MARK: - Layout

    /// The picture above a step, in a card: who gets what (share), and the
    /// practice directory. The other steps carry their own content.
    var heroHeight: CGFloat {
        switch flow.step {
        case .agent, .voice, .permissions: return 0
        case .share: return 150
        case .practice: return Self.practiceHeight * Self.practiceScale
        }
    }

    /// The practice stage is drawn at 720 points wide and shown smaller here.
    static let practiceScale: CGFloat = 0.8

    /// Installer-style: the steps down the left, the page on the right, and
    /// Back and Continue at the bottom right.
    var stepPage: some View {
        HStack(spacing: 0) {
            sidebar.frame(width: Self.sidebarWidth)
            Divider()
            VStack(spacing: 0) {
                scrolling {
                    VStack(alignment: .leading, spacing: 0) {
                        header
                        if heroHeight > 0 {
                            hero.frame(height: heroHeight).frame(maxWidth: .infinity)
                                .background(RoundedRectangle(cornerRadius: 12).fill(OB.card))
                                .clipShape(RoundedRectangle(cornerRadius: 12))
                                .overlay(RoundedRectangle(cornerRadius: 12).stroke(OB.line, lineWidth: 1))
                                .padding(.top, 18)
                                .accessibilityHidden(true)
                        }
                        stepBody.padding(.top, 18)
                    }
                    .padding(.horizontal, 32)
                    .padding(.top, 30)
                    .padding(.bottom, 16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                Divider()
                footer.padding(.horizontal, 24).padding(.vertical, 14)
            }
        }
    }

    /// A ScrollView in the app (large text never clips); plain in the PNG
    /// renderer, so a page is drawn top-down in one piece.
    @ViewBuilder func scrolling<C: View>(@ViewBuilder _ content: () -> C) -> some View {
        if isStatic {
            content().frame(minHeight: 0, maxHeight: .infinity, alignment: .top).clipped()
        } else {
            ScrollView { content() }.frame(maxHeight: .infinity)
        }
    }

    /// The app, then the three steps and the optional practice, each with its
    /// state as a symbol and a word for VoiceOver (never colour alone).
    var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                PilotMark(size: 20)
                    .frame(width: 38, height: 38)
                    .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Theme.Palette.stratos))
                VStack(alignment: .leading, spacing: 1) {
                    Text("2PixelPilot").font(.headline).foregroundStyle(OB.ink)
                    Text("Setup").font(.caption).foregroundStyle(OB.ink2)
                }
            }
            .accessibilityHidden(true)
            .padding(.bottom, 26)
            VStack(alignment: .leading, spacing: 4) {
                ForEach(OnboardingTab.allCases, id: \.self) { tab in
                    stepItem(tab.name, number: tab.number, state: tabState(tab))
                }
                stepItem("Try It", number: OnboardingTab.allCases.count + 1,
                         state: flow.step == .practice ? .current : .upcoming, optional: true)
            }
            .accessibilityElement(children: .ignore)
            .obLabel(progressLabel)
            Spacer()
            Label("Esc twice stops everything", systemImage: "keyboard")
                .font(.caption).foregroundStyle(OB.ink2)
                .accessibilityHidden(true)
        }
        .padding(.horizontal, 18)
        .padding(.top, 28)
        .padding(.bottom, 18)
        .frame(maxHeight: .infinity, alignment: .top)
        .background(OB.card)
    }

    enum StepState { case done, current, upcoming }

    func tabState(_ tab: OnboardingTab) -> StepState {
        guard let now = flow.step.tab else { return .done }  // practice: all three done
        return tab == now ? .current : tab.rawValue < now.rawValue ? .done : .upcoming
    }

    func stepItem(_ name: String, number: Int, state s: StepState, optional: Bool = false) -> some View {
        HStack(spacing: 10) {
            ZStack {
                switch s {
                case .done:
                    Image(systemName: "checkmark.circle.fill").font(.system(size: 18)).foregroundStyle(OB.action)
                case .current:
                    Circle().fill(OB.action).frame(width: 18, height: 18)
                    Text("\(number)").font(.system(size: 10, weight: .bold)).foregroundStyle(OB.actionText)
                case .upcoming:
                    Circle().stroke(OB.line, lineWidth: 1.5).frame(width: 17, height: 17)
                    Text("\(number)").font(.system(size: 10, weight: .semibold)).foregroundStyle(OB.ink2)
                }
            }
            .frame(width: 20, height: 20)
            VStack(alignment: .leading, spacing: 0) {
                Text(name).font(.body.weight(s == .current ? .semibold : .regular))
                    .foregroundStyle(s == .upcoming ? OB.ink2 : OB.ink)
                if optional { Text("Optional").font(.caption).foregroundStyle(OB.ink2) }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8).padding(.vertical, 7)
        .background(RoundedRectangle(cornerRadius: 7).fill(s == .current ? OB.surface : Color.clear))
    }

    var progressLabel: String {
        guard let tab = flow.step.tab else { return "All three steps done. Practice, optional." }
        return "Step \(tab.number) of \(OnboardingFlow.tabCount): \(tab.name)"
            + (flow.step == .share ? ", what is sent" : "")
    }

    var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(copy.title)
                .font(.system(size: titleSize, weight: .bold))
                .foregroundStyle(OB.ink)
                .fixedSize(horizontal: false, vertical: true)
                .obLabel(copy.title)
                .accessibilityAddTraits(.isHeader)
            Text(copy.subtitle)
                .font(.system(size: subtitleSize))
                .foregroundStyle(OB.ink2)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    var footer: some View {
        HStack(spacing: 10) {
            if flow.canSkip {
                Button("Skip") { move { $0.skip(facts) } }
                    .buttonStyle(.borderless).foregroundStyle(OB.ink2)
                    .obControl("Skip", hint: skipHint)
            }
            if let note = footerNote {
                Text(note).font(.callout).foregroundStyle(OB.ink2)
            }
            Spacer()
            if flow.canGoBack {
                Button("Back") { move { $0.back() } }
                    .controlSize(.large)
                    .keyboardShortcut(.cancelAction)
                    .obControl("Back", hint: "Goes to the previous step. Esc also goes back.")
            }
            Button(primaryTitle) { primary() }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .keyboardShortcut(.defaultAction)
                .disabled(!primaryEnabled)
                .obControl(primaryTitle, hint: primaryHint + ". Return also does this.")
        }
    }

    var skipHint: String {
        if let target = flow.skipTarget(facts) { return "Keeps the defaults and goes to \(target.name)" }
        return "Keeps the defaults and finishes setup"
    }

    var footerNote: String? {
        switch flow.step {
        case .permissions: return "\(grantedCount) of 3 allowed"
        case .practice where !flow.canFinish(facts): return "Agree to what is sent first"
        default: return nil
        }
    }

    // MARK: - Copy

    struct Copy { let title, subtitle: String }

    var copy: Copy {
        switch flow.step {
        case .agent: return Copy(title: "Pick your agent", subtitle: "It plans every step. Use an account already on this Mac, or set one up.")
        case .share: return Copy(title: "What is sent, and to whom", subtitle: "Nothing leaves your Mac until you agree.")
        case .permissions:
            return grantedCount == 3
                ? Copy(title: "All allowed", subtitle: "2PixelPilot can see, hear and act. Nothing more to do here.")
                : Copy(title: "Let 2PixelPilot see, hear and act", subtitle: "Each button opens the right page in System Settings. Come back here when it is on.")
        case .voice: return Copy(title: "Talk to it", subtitle: "Pick a speech model to keep your voice on this Mac. Answers appear written on screen.")
        case .practice: return Copy(title: "Try it safely", subtitle: "Optional. A practice app, right here; nothing on your Mac is touched.")
        }
    }

    @ViewBuilder var stepBody: some View {
        switch flow.step {
        case .agent: agentStep
        case .share: shareStep
        case .permissions: permissionsStep
        case .voice: voiceStep
        case .practice: practiceStep
        }
    }

    // MARK: - 1b. What is sent

    @ViewBuilder var shareStep: some View {
        VStack(alignment: .leading, spacing: 14) {
            // The disclosure itself, word for word (Disclosure.firstRun).
            Text(state.disclosureText)
                .font(.system(.title3, weight: .medium)).foregroundStyle(OB.ink)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
                .obLabel(state.disclosureText)
                .padding(16)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 14).fill(OB.card))
                .overlay(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2).fill(OB.action).frame(width: 4).padding(.vertical, 14)
                        .accessibilityHidden(true)
                }
            Text(Disclosure.onDeviceSpeech)
                .font(.callout).foregroundStyle(OB.ink2)
                .fixedSize(horizontal: false, vertical: true)
            if let new = state.disclosureNewLine {
                Label(new, systemImage: "exclamationmark.circle.fill")
                    .font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
            }
            HStack(spacing: 12) {
                Text("Share").font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink2)
                OBSegments(label: "Share", options: [(CaptureMode.screen, "Whole screen"), (CaptureMode.app, "Private mode: one app")],
                           selection: $state.captureMode)
            }
            if state.captureMode == .app {
                privateAppRow
                Text(state.sendingText + ".").font(.callout).foregroundStyle(OB.ink2)
            } else {
                Text(Disclosure.privateModeHint + " Turn it on here or later in Settings > Privacy & Safety.")
                    .font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    var privateAppRow: some View {
        HStack(spacing: 10) {
            Text("App to share").font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink2)
            Group {
                if isStatic {
                    OBFieldLook(text: state.privateApp.isEmpty ? "Pick an app" : state.privateApp, placeholder: state.privateApp.isEmpty,
                                menu: true).frame(width: 220)
                } else {
                    Picker("App to share", selection: $state.privateApp) {
                        Text("Pick an app").tag("")
                        ForEach(apps, id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden().frame(width: 220)
                }
            }
            .obControl("App to share in Private mode", hint: "Only this app's windows are sent. The rest is blacked out.")
        }
    }

    // MARK: - 2. Permissions

    var axGranted: Bool { previewGrants?[0] ?? perms.accessibility }
    var screenGranted: Bool { previewGrants?[1] ?? perms.screen }
    var micGranted: Bool { previewGrants?[2] ?? (mic.status == .authorized) }
    var grants: [Bool] { [axGranted, screenGranted, micGranted] }
    var grantedCount: Int { grants.filter { $0 }.count }

    struct PermissionInfo {
        let icon, name, why, pane: String
    }

    static let permissionInfo = [
        PermissionInfo(icon: "hand.tap.fill", name: ControlPermission.name(),
                       why: "Press buttons and type for you. Stops the moment you touch the mouse.", pane: "Privacy_Accessibility"),
        PermissionInfo(icon: "rectangle.dashed.badge.record", name: "Screen Recording",
                       why: "See your screen, so it knows where to click.", pane: "Privacy_ScreenCapture"),
        PermissionInfo(icon: "mic.fill", name: "Microphone",
                       why: "Hear you while you hold the talk keys.", pane: "Privacy_Microphone"),
    ]

    @ViewBuilder var permissionsStep: some View {
        let focus = PermissionFocus.rows(grants)
        VStack(spacing: 0) {
            ForEach(0..<3, id: \.self) { i in
                permissionRow(i, state: focus[i])
                if i < 2 { Divider().padding(.leading, 62) }
            }
        }
        .background(RoundedRectangle(cornerRadius: 12).fill(OB.card))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(OB.line, lineWidth: 1))
        if grantedCount < 3 {
            Text("Not now? Continue, and turn them on later in Settings > Privacy & Safety. If macOS asks to quit and reopen, setup comes back here.")
                .font(.callout).foregroundStyle(OB.ink2).padding(.top, 12).fixedSize(horizontal: false, vertical: true)
        }
    }

    /// One permission: what it is for, then Allowed, or the button that opens
    /// its page (filled for the one to do next).
    func permissionRow(_ i: Int, state focus: PermissionFocus) -> some View {
        let p = Self.permissionInfo[i]
        let isMic = i == 2
        let button = isMic && mic.status == .notDetermined ? "Allow…" : "Open Settings…"
        let settingsHint = i == 0 ? ControlPermission.settingsHint() : "Opens Privacy & Security > \(p.name). Turn on \(AppIdentity.current.name) there."
        return HStack(spacing: 14) {
            Image(systemName: p.icon).font(.system(size: 15, weight: .semibold)).foregroundStyle(.white)
                .frame(width: 32, height: 32)
                .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(focus == .done ? OB.ok : Theme.Palette.stratos))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(p.name).font(.headline).foregroundStyle(OB.ink)
                Text(p.why).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                if focus != .done, isMic, let note = micNote { Text(note).font(.callout.weight(.semibold)).foregroundStyle(OB.ink) }
                if focus != .done, i == 0, let note = ControlPermission.note() {
                    Text(note).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityElement(children: .ignore)
            .obLabel(focus == .done ? "\(p.name): allowed. \(p.why)" : "\(p.name): not allowed yet. \(p.why)")
            Spacer(minLength: 8)
            if focus == .done {
                OBStatusTag(on: true, onText: "Allowed").accessibilityHidden(true)
            } else {
                let open = {
                    if isMic {
                        Task { await mic.resolve { PermissionsModel.open(p.pane) } }
                    } else {
                        PermissionsModel.open(p.pane)
                    }
                }
                Group {
                    if focus == .current {
                        Button(button, action: open).buttonStyle(.borderedProminent)
                    } else {
                        Button(button, action: open).buttonStyle(.bordered)
                    }
                }
                .disabled(isMic && mic.requesting)
                .obControl(button == "Allow…" ? "Allow \(p.name)" : "Open System Settings for \(p.name)",
                           hint: (button == "Allow…" ? "macOS asks you once" : settingsHint) + (focus == .current ? "" : ". Not yet allowed."))
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
    }

    var micNote: String? {
        switch mic.status {
        case .denied: return "Turn on \(AppIdentity.current.name) in Privacy & Security > Microphone."
        case .restricted: return "Your Mac restricts microphone access."
        default: return nil
        }
    }

    // MARK: - Practice (optional)

    @ViewBuilder var practiceStep: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Button { runGuide() } label: {
                    Label(guide == .idle ? "Show Me" : "Run Again", systemImage: "play.fill").labelStyle(.titleAndIcon)
                }
                .buttonStyle(.bordered)
                .controlSize(.large)
                .disabled(guide.running)
                .obControl(guide == .idle ? "Show me" : "Run again",
                           hint: "2PixelPilot searches a practice directory in the picture above. Nothing on your Mac is touched.")
                Text(guide.caption).foregroundStyle(OB.ink2)
                    .obLabel("Practice: \(guide.caption)")
                Spacer(minLength: 8)
                Button(hasKey ? "Try a dry run on your screen" : "Try \u{201C}\(AppState.instantDemoText)\u{201D} on your screen") {
                    hasKey ? state.runDemo() : state.runInstantDemo()
                }
                .buttonStyle(.borderless).foregroundStyle(OB.accentText)
                .disabled(!flow.maySend(facts) || state.demo == .running)
                .obControl(hasKey ? "Try a dry run on your own screen" : "Try \(AppState.instantDemoText) on your screen",
                           hint: "Dry run: 2PixelPilot looks and plans on your real screen, and clicks nothing. Uses the model you picked.")
            }
            if let line = demoLine { Text(line).font(.callout).foregroundStyle(OB.ink2).lineLimit(2) }
            OBGroup {
                HStack(spacing: 12) {
                    rowIcon("cursorarrow.click.2")
                    Text("Mode").foregroundStyle(OB.ink)
                    Spacer(minLength: 8)
                    OBSegments(label: "Mode", options: [(InputMode.background, "Background: acts for you"),
                                                        (.guide, "Guide: points, you click")],
                               selection: $state.mode)
                }
                safetyRow(lead: HStack(spacing: 3) { OBKeycap(text: "esc", small: true); OBKeycap(text: "esc", small: true) },
                          text: "Press Esc twice to stop everything, any time.",
                          spoken: "Press Escape twice to stop everything, any time.")
                safetyRow(lead: rowIcon("hand.raised.fill"),
                          text: state.confirmRisky
                            ? "It asks first before sends, deletes, purchases, payments and passwords."
                            : "Asking first is off. Turn it on in Settings > Privacy & Safety.")
                openLine
            }
            OBGroup {
                OBSwitch(title: "Open 2PixelPilot at login", detail: launchNote,
                         isOn: Binding(get: { launchAtLogin }, set: { on in
                             state.loginItem.set(on)
                             launchAtLogin = state.loginItem.isOn
                             launchNote = state.loginItem.note
                         }), hint: "Starts 2PixelPilot when you log in")
                OBSwitch(title: "Remember me and my tasks", detail: "Kept on this Mac. What helps with a request goes with it.",
                         isOn: $state.companion.memoryEnabled, hint: "Memory of what you tell 2PixelPilot about yourself and of your earlier tasks")
            }
        }
    }

    func rowIcon(_ symbol: String) -> some View {
        Image(systemName: symbol).font(.system(size: 13, weight: .semibold)).foregroundStyle(.white)
            .frame(width: 26, height: 26)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.Palette.stratos))
            .accessibilityHidden(true)
    }

    func safetyRow<Lead: View>(lead: Lead, text: String, spoken: String? = nil) -> some View {
        HStack(spacing: 12) {
            lead.accessibilityHidden(true)
            Text(text).foregroundStyle(OB.ink)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .ignore)
        .obLabel(spoken ?? text)
    }

    /// How to open the command box later, also when the menu-bar icon hides behind the notch.
    /// Only a shortcut that works on this Mac is offered; a clash is said plainly.
    var openLine: some View {
        let open = state.workingOpenShortcut
        let fallback = "Open 2PixelPilot any time from its menu-bar icon, or open the app again from Finder."
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 12) {
                if let open { OBKeycap(text: open.display, small: true) } else { rowIcon("menubar.arrow.up.rectangle") }
                Text(open == nil ? fallback : "opens 2PixelPilot from any app, even when its menu-bar icon is hidden.")
                    .foregroundStyle(OB.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let note = state.openShortcutNote {
                Label(note, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(OB.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .ignore)
        .obLabel((open.map { "Press \($0.words) to open 2PixelPilot from any app, even when its menu-bar icon is hidden." }
                  ?? fallback) + (state.openShortcutNote.map { " " + $0 } ?? ""))
    }

    var demoLine: String? {
        switch state.demo {
        case .idle: return nil
        case .running: return state.brainNote ?? "Planning on your screen"
        case .done(let n, _): return state.demoInstant ? "Ran instantly. Dry run, nothing moved." : "Planned \(n) step\(n == 1 ? "" : "s"). Nothing was clicked."
        case .failed(let why): return why
        }
    }

    func runGuide() {
        guideTask?.cancel()
        guideTask = Task { @MainActor in
            for phase in GuidePhase.script {
                withAnimation(reduceMotion ? nil : .spring(response: 0.6, dampingFraction: 0.8)) { guide = phase }
                AccessibilityNotification.Announcement(phase.caption).post()
                do { try await Task.sleep(for: .milliseconds(reduceMotion ? 700 : 1100)) } catch { return }
            }
            if state.voiceOn { state.playTestReply("Found one result: Jev Lindqvist.") }
        }
    }

    // MARK: - Hero art

    @ViewBuilder var hero: some View {
        ZStack {
            switch flow.step {
            case .agent, .voice: EmptyView()
            case .share: ShareArt(recipients: state.shownRecipients, privateApp: state.captureMode == .app ? (state.sharedApp ?? "One app") : nil)
            case .permissions: EmptyView()
            case .practice:
                PracticeStage(phase: guide)
                    .scaleEffect(Self.practiceScale)
                    .frame(width: 720 * Self.practiceScale, height: Self.practiceHeight * Self.practiceScale)
            }
        }
    }
}

enum GuidePhase: Int, CaseIterable {
    case idle, asked, clickField, typing, pressSearch, done

    static let script: [GuidePhase] = [.asked, .clickField, .typing, .pressSearch, .done]

    var running: Bool { self != .idle && self != .done }

    var caption: String {
        switch self {
        case .idle: return "Watch it search a practice app."
        case .asked: return "You said: search the directory for Jev."
        case .clickField: return "Clicking the search field"
        case .typing: return "Typing Jev"
        case .pressSearch: return "Pressing Search"
        case .done: return "Done. Your pointer never moved."
        }
    }
}

// MARK: - Environment

private struct OnboardingStaticKey: EnvironmentKey { static let defaultValue = false }

extension EnvironmentValues {
    /// True while rendering onboarding to PNG: AppKit-backed controls are
    /// drawn as lookalikes, which ImageRenderer can draw.
    var onboardingStatic: Bool {
        get { self[OnboardingStaticKey.self] }
        set { self[OnboardingStaticKey.self] = newValue }
    }
}

/// A text field or menu drawn in SwiftUI (PNG renderer only).
struct OBFieldLook: View {
    let text: String
    var placeholder = false
    var mono = false
    var menu = false
    var body: some View {
        HStack {
            Text(text).font(mono ? .system(.body, design: .monospaced) : .body)
                .foregroundStyle(placeholder ? OB.ink2 : OB.ink).lineLimit(1)
            Spacer(minLength: 4)
            if menu { Image(systemName: "chevron.up.chevron.down").font(.system(size: 10, weight: .semibold)).foregroundStyle(OB.ink2) }
        }
        .padding(.horizontal, 8).frame(height: 26)
        .background(RoundedRectangle(cornerRadius: 6).fill(OB.surface))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(OB.line, lineWidth: 1))
    }
}

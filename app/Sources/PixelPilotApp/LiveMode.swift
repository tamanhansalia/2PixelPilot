import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// Live mode as a feature of its own, next to Hands-free: a realtime cloud
/// voice (Gemini Live or OpenAI Realtime) you can talk over.
///
/// Hands-free and spoken replies do not depend on anything here. With the
/// setting off, `chosen` is never true and every hook reads as if this file
/// were not there. To take the feature out: delete this file and its tests,
/// then the lines that name `liveMode`, `LiveModeRow` and `LiveModeSection`.
struct LiveMode: Equatable {
    static let settingKey = "liveModeEnabled"
    /// Settings > Voice > Live Mode: offer it beside Hands-free. Off until turned on.
    var enabled = false
    /// The live session that runs, or waits for consent, is this one, not Hands-free.
    var chosen = false
    /// The last switch turned on was this one, so `liveError` is about it.
    var usedLast = false
}

extension AppState {
    /// Live has its own switch: only where Hands-free took the place of the usual one.
    var offersLiveMode: Bool { liveMode.enabled && offersHandsFree }

    /// The usual switch starts Hands-free, not a cloud session.
    var startsHandsFree: Bool { offersHandsFree && !liveMode.chosen }

    /// Live mode is on, or waits for the user to accept its company.
    var liveModeActive: Bool { liveMode.chosen && (live || wantsLive) }

    /// What the usual switch (Hands-free, or Live without this feature) shows.
    var usualLiveOn: Bool { live && !(offersLiveMode && liveMode.chosen) }

    /// Live streams the microphone, so a voice kept on this Mac rules it out.
    /// Turning on Live mode is the user's word that this session's voice may
    /// go to its model although a downloaded speech model writes down the talk
    /// keys. "Voice stays on this Mac" is never overruled.
    var liveKeptOut: Bool {
        if liveMode.chosen { return voiceLocal || (speechModel.isEmpty && voiceStaysLocal) }
        return voiceKeptLocal || voiceStaysLocal
    }

    func setLiveModeEnabled(_ on: Bool) {
        guard on != liveMode.enabled else { return }
        if !on { setLiveMode(false) }
        liveMode.enabled = on
        defaults.set(on, forKey: LiveMode.settingKey)
        liveError = nil
    }

    func setLiveMode(_ on: Bool) {
        guard on else {
            guard liveMode.chosen else { return }
            switchLive(false)
            leaveLiveMode()
            return
        }
        guard offersLiveMode, !liveModeActive else { return }
        if live { endLive(notify: true) }  // Hands-free and Live never run together
        liveMode.chosen = true
        liveMode.usedLast = true
        session?.speakLive = liveVoice
        switchLive(true)
        if !live && !wantsLive { leaveLiveMode() }  // refused, or no microphone
    }

    /// Live mode ended: everything reads as Hands-free again.
    func leaveLiveMode() {
        guard liveMode.chosen else { return }
        liveMode.chosen = false
        wantsLive = false
        if needsDisclosure && disclosureAccepted { needsDisclosure = false }  // it was asked for Live only
        session?.speakLive = liveVoice
    }

    var liveModeCompany: String {
        LiveProviders.choices.first { $0.spec == liveSpec }?.company == "OpenAI" ? "OpenAI" : "Google"
    }

    var liveModeHint: String {
        if liveMode.chosen && wantsLive { return "Waiting for your OK to share with \(liveModeCompany)." }
        if liveMode.chosen && live { return liveRan ? "Listening. Just talk; you can talk over it." : "Starting…" }
        return "Talk back and forth in real time. Your voice and screen go to \(liveModeCompany)."
    }
}

/// The Live switch under Hands-free.
struct LiveModeRow: View {
    @ObservedObject var state: AppState

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Live")
                if !state.live, state.liveMode.usedLast, let error = state.liveError {
                    Text(error).font(.caption).foregroundStyle(P.cutaway)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                } else {
                    Text(state.liveModeHint).font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer()
            Toggle("Live mode", isOn: Binding(get: { state.liveModeActive }, set: { state.setLiveMode($0) }))
                .toggleStyle(.switch).controlSize(.small).labelsHidden()
        }
    }
}

/// Settings > Voice > Live Mode, while Hands-free has the usual switch.
/// `details`: the voice and its key, shown once it is on.
struct LiveModeSection<Details: View>: View {
    @ObservedObject var state: AppState
    @ViewBuilder var details: Details

    var body: some View {
        Section {
            Toggle(isOn: Binding(get: { state.liveMode.enabled }, set: { state.setLiveModeEnabled($0) })) {
                Text("Live mode")
                Text("Adds a Live switch under Hands-free. Hands-free and spoken replies stay as they are.")
            }
            if state.liveMode.enabled { details }
        } header: {
            Text("Live Mode")
        } footer: {
            Text("A real-time voice you can talk over. While Live is on, your voice and screen stream to \(state.liveModeCompany), which may charge for it. It needs its own API key and always speaks its replies.")
        }
    }
}

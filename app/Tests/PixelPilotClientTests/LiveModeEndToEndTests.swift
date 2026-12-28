import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Live mode end to end with the real Google voice: the real client, the real
/// brain (with the on-device speech model picked, as beside Hands-free) and
/// Gemini Live. Its tools are switched off in this brain, so nothing is ever
/// opened, clicked or typed, and the voice plays at volume 0.
///
/// Opt in; it uses the Gemini key in the environment for about 40 seconds:
///
///   PIXELPILOT_E2E_LIVE=1 GEMINI_API_KEY=... app/scripts/test.sh --filter LiveModeEndToEndTests
@Suite(.serialized) struct LiveModeEndToEndTests {
    static var enabled: Bool {
        let env = ProcessInfo.processInfo.environment
        return env["PIXELPILOT_E2E_LIVE"] != nil && env["GEMINI_API_KEY"]?.isEmpty == false && BrainProcessTests.hasVenv
    }

    static let brain = """
    import sys
    from pixelpilot.live.agent import LiveAgent
    async def nothing(self, *a, **k): return {"ok": True}
    LiveAgent.tool_act = LiveAgent.tool_task = LiveAgent.tool_draw = nothing
    from pixelpilot.cli import main
    sys.exit(main())
    """

    @MainActor @Test(.enabled(if: LiveModeEndToEndTests.enabled)) func aSpokenConversationWithGemini() async throws {
        let port = BrainProcessTests().freePort(), token = BrainLaunch.newOwnerToken()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: BrainProcessTests.venvPython)
        p.arguments = ["-c", Self.brain, "serve", "--host", "127.0.0.1", "--port", String(port),
                       "--app-provider", "chatgpt:gpt-6.1-terra", "--stt", "parakeet:v3", "--stt-language", "en"]
        var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasSuffix("_API_KEY") || $0.key == "GEMINI_API_KEY" }
        env["PYTHONPATH"] = BrainProcessTests.root + "/src"
        env["PIXELPILOT_OWNER_TOKEN"] = token
        p.environment = env
        try p.run()
        defer { p.terminate() }
        let wait = HandsFreeEndToEndTests().waitUntil
        await wait(30) { BrainProcess.listening(host: "127.0.0.1", port: port) }

        var cfg = SessionConfig()
        cfg.brainURL = URL(string: "ws://127.0.0.1:\(port)/v1/session")!
        cfg.ownerToken = token
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        cfg.interruptOnUserInput = false  // someone may be using this Mac
        cfg.speakLive = true
        let s = ClientSession(config: cfg, overlay: OverlayController())
        s.makeTap = { InputTapStartTests.tap($0, enabled: true) }
        let macVoice = HandsFreeEndToEndTests.HeardSpeech()
        s.speaker = macVoice
        s.voice.node.volume = 0
        var connected = false, said: [String] = [], cuts = 0, states: [LiveState] = []
        s.events.connected = { _ in connected = true }
        s.events.liveTranscript = { if $0.role == "agent", $0.final == true { said.append($0.text) } }
        s.events.liveActivity = { if $0.interrupted == true { cuts += 1 } }
        s.events.liveState = { states.append($0) }
        s.start()
        defer { s.close() }
        await wait(10) { connected }

        // Without the user's choice the voice still never leaves this Mac.
        s.startLive(provider: LiveProviders.appDefault)
        await wait(5) { !states.isEmpty }
        #expect(states.last?.on == false && s.live == nil)
        s.startLive(provider: LiveProviders.appDefault, cloudVoice: true)
        await wait(15) { states.count > 1 }
        try #require(states.last?.on == true, "\(states.last?.error ?? "no answer")")

        var room = Data(), seq: UInt32 = 0
        let mic = Timer(timeInterval: 0.04, repeats: true) { _ in
            var chunk = Data(room.prefix(1_920))
            room.removeFirst(chunk.count)
            chunk.append(Data(count: 1_920 - chunk.count))
            seq += 1
            s.sendAudio(chunk, seq: seq)
        }
        RunLoop.main.add(mic, forMode: .common)
        defer { mic.invalidate() }

        /// Say `text`; how long after its last sound the voice starts.
        func say(_ text: String) async throws -> Double? {
            await wait(12) { !s.voice.isPlaying }
            room = try HandsFreeEndToEndTests.sound(text)
            await wait(8) { room.isEmpty }
            let end = Date()
            await wait(8) { s.voice.isPlaying }
            return s.voice.isPlaying ? Date().timeIntervalSince(end) : nil
        }
        let hello = try await say("Hello, can you hear me?")
        #expect(hello != nil, "a spoken answer")
        let sum = try await say("What is two plus two?")
        #expect(sum != nil)
        await wait(8) { said.last.map { $0.lowercased().contains("four") || $0.contains("4") } ?? false }
        #expect(said.last.map { $0.lowercased().contains("four") || $0.contains("4") } ?? false, "\(said)")

        // Talk over a long answer: the voice stops at once.
        _ = try await say("Tell me a long story about a dragon.")
        try await Task.sleep(nanoseconds: 2_000_000_000)
        let before = cuts, start = Date()
        room = try HandsFreeEndToEndTests.sound("Wait, please stop the story now.")
        await wait(5) { cuts > before }
        let cut = Date().timeIntervalSince(start)
        #expect(cuts > before, "talking over it cuts the voice")

        s.stopLive()
        await wait(5) { s.live == nil }
        #expect(s.live == nil && !s.voice.isPlaying)
        #expect(macVoice.spoken.isEmpty)  // one voice at a time
        #expect(s.executor.postedCount == 0)
        print("live e2e: hello \(hello ?? -1) s, sum \(sum ?? -1) s, cut \(cut) s, said \(said)")
    }
}

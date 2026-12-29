import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// A line planned on an older picture is refused when the pixels at its
/// target changed since. A scroll presses no button, so that cost it a whole
/// new plan for a playing video: it goes ahead, unless the picture now shows
/// another display or another part of the screen. Offline, dry-run.
@Suite struct ScrollStaleTests {
    static let first = Mapping(shotW: 1000, shotH: 800, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 800, scale: 1))

    /// The outcome of `line`, planned on a picture 3 s old, after the pixels
    /// at (500, 400) changed; `now` is what the newest picture shows.
    @MainActor static func run(_ line: String, now: Mapping = first) async throws -> ExecOutcome {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        let t = s.clock.now()
        s.history.record(seq: 1, ts: t - 3, changedRect: [])
        s.history.record(seq: 2, ts: t, changedRect: [490, 390, 20, 20])
        s.frames = [1: first, 2: now]
        s.latest = now
        var out: ExecOutcome?
        s.events.commandDone = { _, o in out = o }
        s.queue = [WireCommand(cmdID: "c1", line: line, frameSeq: 1, mode: "dry-run")]
        s.pump()
        for _ in 0..<200 where out == nil { try await Task.sleep(for: .milliseconds(5)) }
        return try #require(out)
    }

    @MainActor @Test func aScrollGoesAheadWhenPixelsUnderItMoved() async throws {
        let out = try await Self.run("scroll 500 400 0 -300")
        #expect(out.ok && out.planned.contains { $0.kind == .scroll })
        // What presses a button there is still refused.
        for line in ["click 500 400", "double 500 400", "drag 500 400 600 400"] {
            #expect(try await Self.run(line).error == "stale_target", "\(line)")
        }
    }

    @MainActor @Test func aScrollIsRefusedWhenThePictureIsOfAnotherPlace() async throws {
        let second = DisplayGeometry(id: 2, x: 1000, y: 0, widthPt: 1000, heightPt: 800, scale: 1)
        #expect(try await Self.run("scroll 500 400 0 -300", now: Mapping(shotW: 1000, shotH: 800, display: second)).error == "stale_target")
        // Private mode: the shared window moved, so the same pixel is another point.
        let moved = DisplayGeometry(id: 1, x: 200, y: 0, widthPt: 1000, heightPt: 800, scale: 1)
        #expect(try await Self.run("scroll 500 400 0 -300", now: Mapping(shotW: 1000, shotH: 800, display: moved)).error == "stale_target")
    }
}

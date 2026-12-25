import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Regression: without Input Monitoring macOS can return an input tap that is
/// disabled. It hears no Esc and no takeover, so it must count as no tap.
@Suite struct InputTapStartTests {
    /// A plain port in place of a real tap: needs no permission, hears nothing.
    static func tap(_ clock: SessionClock, enabled: Bool) -> UserInputTap {
        let t = UserInputTap(clock: clock)
        t.createTap = { _, _ in CFMachPortCreate(nil, { _, _, _, _ in }, nil, nil) }
        t.isEnabled = { _ in enabled }
        return t
    }

    @MainActor @Test func aDisabledTapFailsToStartAndIsRemoved() {
        let t = Self.tap(SessionClock(), enabled: false)
        #expect(!t.start())
        #expect(t.error != nil)
        #expect(t.tap == nil && t.source == nil)
    }

    @MainActor @Test func anEnabledTapStarts() {
        let t = Self.tap(SessionClock(), enabled: true)
        #expect(t.start())
        #expect(t.error == nil && t.tap != nil)
        t.stop()
    }

    @MainActor @Test func driveNeverConnectsWithADisabledTap() {
        var cfg = SessionConfig()
        cfg.brainURL = URL(string: "ws://127.0.0.1:9/v1/session")!  // nothing listens here
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let session = ClientSession(config: cfg)
        session.makeTap = { Self.tap($0, enabled: false) }
        var why: String?
        session.events.disconnected = { why = $0 }
        session.start()
        #expect(why == "Drive requires Input Monitoring")
        #expect(session.connection.task == nil)
        session.close()
    }
}

@Test func wheelReportsOnlyUserDirectionAndCoalescesMomentum() throws {
    let tap = UserInputTap(clock: SessionClock())
    var gestures: [String] = []
    tap.onScroll = { gestures.append($0) }
    let ours = try #require(CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2,
                                     wheel1: -30, wheel2: 0, wheel3: 0))
    ours.setIntegerValueField(.eventSourceUserData, value: PixelPilot.eventTag)
    tap.wheel(ours, at: 0)
    #expect(gestures.isEmpty)
    let wheel = try #require(CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2,
                                     wheel1: -30, wheel2: 0, wheel3: 0))
    wheel.setIntegerValueField(.scrollWheelEventPointDeltaAxis1, value: -30)
    tap.wheel(wheel, at: 1)
    tap.wheel(wheel, at: 1.1)
    tap.wheel(wheel, at: 2)
    wheel.setIntegerValueField(.scrollWheelEventPointDeltaAxis1, value: 12)
    tap.wheel(wheel, at: 2.1)
    #expect(gestures == ["down", "down", "up"])
}

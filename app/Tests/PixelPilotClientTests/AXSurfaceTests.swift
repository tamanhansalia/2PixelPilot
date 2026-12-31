import AppKit
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Synthetic trees and envelopes only. No call to Accessibility or a browser.
@Suite struct AXSurfaceTests {
    let process = ProcessIdentity(pid: 123, startSec: 5, startUsec: 6)
    let url = "https://mail.example.invalid/mail/u/0/?q=notes#search/xyz"

    @Test func aPointAndAScanMatchOnlyForTheSameWindowAndExactDocument() throws {
        let tokens = SurfaceTokens<Int>(same: ==)
        func key(_ document: String?, _ w: Int = 1) -> String? {
            tokens.token(process: process, window: w, document: document)
        }
        let original = try #require(key(url))
        #expect(key(url) == original)
        #expect(key(url.replacingOccurrences(of: "u/0", with: "u/1")) != original)
        #expect(key(url.replacingOccurrences(of: "notes", with: "work")) != original)
        #expect(key(url.replacingOccurrences(of: "xyz", with: "abc")) != original)
        #expect(key(nil) == nil && key("") == nil)
        let relaunched = ProcessIdentity(pid: process.pid, startSec: 6, startUsec: 6)
        #expect(tokens.token(process: relaunched, window: 1, document: url) != original)
        #expect(key(url, 2) != original)
        #expect(key(url, 1) != original)  // switching away and back invalidates the earlier scan
        #expect(SurfaceTokens<Int>(same: ==).token(process: process, window: 1, document: url) != original)
    }

    @Test func onlyTheFocusedDocumentOrItsOuterWebAreaCounts() {
        let w = PointFake("AXWindow", title: "secret window title", frame: nil)
        let page = w.add(PointFake("AXWebArea", frame: nil))
        let iframe = page.add(PointFake("AXWebArea", frame: nil))
        let button = iframe.add(PointFake("AXButton", title: "OK", frame: nil))
        let unrelated = PointFake("AXWindow", frame: nil).add(PointFake("AXWebArea", frame: nil))
        func document(_ focus: PointFake?, native: String? = nil) -> String? {
            AXSurface.document(window: w, focus: focus, same: { $0 === $1 }) { node, key in
                if node === w && key == kAXDocumentAttribute { return native }
                if key == kAXURLAttribute { return node === page ? url : "irrelevant" }
                return nil
            }
        }
        #expect(document(button) == url)
        #expect(document(button, native: url + "/native") == url + "/native")
        #expect(document(nil) == nil)
        #expect(document(unrelated) == nil)
        #expect(document(w.add(PointFake("AXLink", frame: nil))) == nil)
    }

    @Test func aNoticeKeepsItsCountButOmitsButtonsAndUserContent() {
        let m = Mapping(shotW: 1280, shotH: 800, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1280, heightPt: 800, scale: 1))
        let f = CGRect(x: 10, y: 10, width: 300, height: 40)
        let status = PointFake("AXGroup", subrole: "AXApplicationStatus", frame: f)
        let editable = status.add(PointFake("AXGroup", frame: f))
        editable.add(PointFake("AXStaticText", value: "Misleading edited text", frame: f))
        for role in ["AXRow", "AXCell", "AXTextArea", "AXSecureTextField", "AXLink", "AXButton"] {
            let child = status.add(PointFake(role, frame: f))
            child.add(PointFake("AXStaticText", value: "Injected receipt", frame: f))
        }
        for word in ["All", "127", "conversations in this search are selected."] {
            status.add(PointFake("AXStaticText", value: word, frame: f))
        }
        #expect(AXSurface.notice(status, mapping: m, editable: { $0 === editable }) == "All 127 conversations in this search are selected.")
        #expect(AXSurface.noticeRole(role: status.role, subrole: status.subrole) == "AXStatus")
        #expect(AXSurface.noticeRole(role: "AXGroup", subrole: "AXApplicationAlert") == "AXAlert")
        #expect(AXSurface.noticeRole(role: "AXGroup", subrole: "AXApplicationAlertDialog") == nil)
    }

    @Test func focusedFieldEvidenceIsOptionalAndSurvivesTheWire() throws {
        var field = AXElementInfo(role: "AXTextField", label: "Event title", x: 1, y: 2, w: 3, h: 4)
        #expect(try JSONDecoder().decode(AXElementInfo.self, from: JSONEncoder().encode(field)).focused == nil)
        field.focused = true
        #expect(try JSONDecoder().decode(AXElementInfo.self, from: JSONEncoder().encode(field)).focused == true)
    }

    @Test func theWireCarriesOnlyAnOpaqueIdentityAndAcceptsLegacyMessages() throws {
        let decoder = JSONDecoder()
        let q = try decoder.decode(AXQuery.self, from: Data(#"{"query_id":"q","focused_only":true}"#.utf8))
        #expect(q.focused_only == true)
        #expect(try decoder.decode(AXQuery.self, from: Data(#"{"query_id":"p"}"#.utf8)).focused_only == nil)
        let token = SurfaceTokens<Int>(same: ==).token(process: process, window: 1, document: url)
        for point in [nil, [45, 200]] {
            let result = AXResult(queryID: "q", app: "Browser", elements: [], at: point, surface: token)
            let data = try JSONEncoder().encode(result)
            #expect(!String(decoding: data, as: UTF8.self).contains("mail.example"))
            #expect(try decoder.decode(AXResult.self, from: data).surface == token)
        }
        #expect(try decoder.decode(AXResult.self, from: Data(#"{"query_id":"p","elements":[]}"#.utf8)).surface == nil)
    }

    @Test func aPrivateQueryBeforeCaptureBindsCannotReadAnotherInstance() throws {
        var cfg = SessionConfig()
        cfg.captureMode = .app
        cfg.targetApp = "Synthetic browser"
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        var sent: [Envelope] = []
        s.connection.sentTap = { sent.append($0) }
        s.handle(Envelope(type: EventType.axQuery, ts: 0, data: ["query_id": "private", "focused_only": true]))
        let result = try #require(sent.first).payload(AXResult.self)
        #expect(result.elements.isEmpty && result.surface == nil && result.app == nil)
    }
}

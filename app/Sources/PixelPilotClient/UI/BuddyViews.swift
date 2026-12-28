import AppKit
import SwiftUI

/// The 2PixelPilot pointer: a swept dart with softened corners, its tip at
/// (3, 3) of a 28 x 28 box, which is the hotspot. The companion, the menu-bar
/// mark and the app icon all use it.
public struct PilotShape: Shape {
    public init() {}
    /// Corners in the 28 x 28 box, with the radius each one is rounded by.
    static let corners: [(x: CGFloat, y: CGFloat, r: CGFloat)] = [
        (3, 3, 0.9), (26, 12.6, 1.5), (13.4, 13.4, 1.2), (12.6, 26, 1.5),
    ]
    public func path(in rect: CGRect) -> Path {
        let k = rect.width / 28, c = Self.corners
        func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: rect.minX + x * k, y: rect.minY + y * k) }
        var path = Path()
        for i in c.indices {
            let here = c[i], last = c[(i + c.count - 1) % c.count], next = c[(i + 1) % c.count]
            let a = CGVector(dx: last.x - here.x, dy: last.y - here.y), b = CGVector(dx: next.x - here.x, dy: next.y - here.y)
            let la = hypot(a.dx, a.dy), lb = hypot(b.dx, b.dy)
            // The curve leaves each side where a circle of radius r would touch it.
            let t = here.r / tan(acos((a.dx * b.dx + a.dy * b.dy) / (la * lb)) / 2)
            let into = p(here.x + a.dx / la * t, here.y + a.dy / la * t)
            if i == 0 { path.move(to: into) } else { path.addLine(to: into) }
            path.addQuadCurve(to: p(here.x + b.dx / lb * t, here.y + b.dy / lb * t), control: p(here.x, here.y))
        }
        path.closeSubpath()
        return path
    }
}

/// The logo: two pointers in formation, yours and the one that works for you.
public enum Formation {
    /// Both pointers in a square, close together: the menu bar and small marks.
    public static func small(in r: CGRect) -> (front: Path, back: Path) {
        let u = r.width / 20
        func at(_ x: CGFloat, _ y: CGFloat, _ k: CGFloat) -> Path {
            PilotShape().path(in: CGRect(x: r.minX + x * u, y: r.minY + y * u, width: 28 * k * u, height: 28 * k * u))
        }
        return (at(-1.6, -1.6, 0.62), at(4.4, 4.2, 0.6))
    }
}

/// The logo on its green tile, as in the app icon.
public struct PilotLogo: View {
    let size: CGFloat
    public init(size: CGFloat) { self.size = size }

    public var body: some View {
        // The icon's own grid: a tile of 824 points, pointers of 19 points a unit.
        let u = size / 824
        let front = PilotShape().path(in: CGRect(x: 76 * u, y: 96 * u, width: 532 * u, height: 532 * u))
        let back = PilotShape().path(in: CGRect(x: 252 * u, y: 226 * u, width: 532 * u, height: 532 * u))
        let P = Theme.Palette.self
        ZStack {
            RoundedRectangle(cornerRadius: 190 * u, style: .continuous)
                .fill(LinearGradient(colors: [P.tileTop, P.tileBottom], startPoint: .top, endPoint: .bottom))
            back.fill(P.wingman)
            front.stroke(P.tileEdge, style: StrokeStyle(lineWidth: 30 * u, lineJoin: .round))
            front.fill(LinearGradient(colors: [.white, P.steelDeep],
                                      startPoint: UnitPoint(x: 136 / 824, y: 156 / 824), endPoint: UnitPoint(x: 436 / 824, y: 456 / 824)))
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

/// The companion's pointer in its state colour. 28 x 28, tip at (3, 3). The
/// name tag beside it carries the word and the mark, so colour is never alone.
public struct BuddyView: View {
    public let state: BuddyState
    public var micLevel: Double = 0
    public var time: Double = 0
    public var breath: Double = 0
    public var burst: Double? = nil  // seconds since a done burst started

    public init(state: BuddyState, micLevel: Double = 0, time: Double = 0, breath: Double = 0, burst: Double? = nil) {
        self.state = state
        self.micLevel = micLevel
        self.time = time
        self.breath = breath
        self.burst = burst
    }

    public var body: some View {
        ZStack {
            if let b = burst, b < 0.6 {
                Circle().stroke(Theme.Palette.canopy, lineWidth: 2)
                    .frame(width: 22, height: 22)
                    .scaleEffect(0.6 + 1.6 * (b / 0.6))
                    .opacity(0.5 * (1 - b / 0.6))
                    .position(Theme.Buddy.center)
            }
            if Theme.Accessibility.increaseContrast {
                PilotShape().stroke(Theme.Palette.ink, style: StrokeStyle(lineWidth: 6, lineJoin: .round))
            }
            PilotShape().stroke(Theme.Palette.steel, style: StrokeStyle(lineWidth: 4, lineJoin: .round))
            PilotShape().fill(Theme.Gradient.color(for: state))
            if state == .thinking && !Theme.Motion.reduce {
                ShimmerBand(time: time).frame(width: 28, height: 28).clipped().mask(PilotShape())
            }
        }
        .frame(width: 28, height: 28)
        .compositingGroup()
        // A plain drop shadow, the same in every state: no coloured glow.
        .shadow(color: .black.opacity(0.3), radius: 2.5, y: 1.5)
        .scaleEffect(1 + 0.035 * breath, anchor: UnitPoint(x: Theme.Buddy.center.x / 28, y: Theme.Buddy.center.y / 28))
        .offset(y: -1.5 * breath)
        .animation(.easeInOut(duration: Theme.Duration.fast), value: state)
        .accessibilityHidden(true)
    }
}

/// A light band sweeping across at 115 degrees every 1.1 s.
struct ShimmerBand: View {
    let time: Double
    var body: some View {
        let phase: Double = time.truncatingRemainder(dividingBy: 1.1) / 1.1
        let colors: [Color] = [Color.clear, Color.white.opacity(0.55), Color.clear]
        let x: CGFloat = -24 + 48 * CGFloat(phase)
        return LinearGradient(colors: colors, startPoint: .leading, endPoint: .trailing)
            .frame(width: 14, height: 48)
            .rotationEffect(.degrees(25))
            .offset(x: x)
            .frame(width: 28, height: 28)
    }
}

/// Where the name tag or the question hangs: its small corner in the pointer's
/// notch, below right of the tip. Near an edge of the screen it goes to the
/// other side. It never covers the tip, nor the user's own pointer when the
/// companion rests beside it.
public struct TagPlace: Equatable {
    /// The corner next to the pointer, and where that corner goes.
    public var corner: Alignment
    public var point: CGPoint

    public static func of(tip: CGPoint, size: CGSize, screen: CGSize) -> TagPlace {
        let left = tip.x + 17 + size.width + 8 > screen.width
        let above = tip.y + 17.5 + size.height + 8 > screen.height
        // Never off the right edge, nor off the left one where neither side has room.
        let right = max(min(tip.x + 3, screen.width), size.width + 8)
        switch (left, above) {
        case (false, false): return TagPlace(corner: .topLeading, point: CGPoint(x: tip.x + 17, y: tip.y + 17.5))
        case (true, false): return TagPlace(corner: .topTrailing, point: CGPoint(x: right, y: tip.y + (right > tip.x + 3 ? 26 : 14)))
        case (false, true): return TagPlace(corner: .bottomLeading, point: CGPoint(x: tip.x + 10, y: tip.y + 1))
        // Above the user's own pointer, which rests up and left of the tip.
        case (true, true): return TagPlace(corner: .bottomTrailing, point: CGPoint(x: right, y: tip.y - 26))
        }
    }

    var leading: Bool { corner == .topLeading || corner == .bottomLeading }
    var top: Bool { corner == .topLeading || corner == .topTrailing }

    public func rect(_ size: CGSize) -> CGRect {
        CGRect(x: leading ? point.x : point.x - size.width, y: top ? point.y : point.y - size.height,
               width: size.width, height: size.height)
    }
}

/// A rounded box whose corner next to the pointer is small.
public struct TagShape: Shape {
    let corner: Alignment
    let radius: CGFloat
    public init(corner: Alignment = .topLeading, radius: CGFloat) {
        self.corner = corner
        self.radius = radius
    }

    public func path(in r: CGRect) -> Path {
        let big = min(radius, r.height / 2), small: CGFloat = 3
        return UnevenRoundedRectangle(topLeadingRadius: corner == .topLeading ? small : big,
                                      bottomLeadingRadius: corner == .bottomLeading ? small : big,
                                      bottomTrailingRadius: corner == .bottomTrailing ? small : big,
                                      topTrailingRadius: corner == .topTrailing ? small : big, style: .continuous).path(in: r)
    }
}

/// The name tag in the pointer's notch: what it is doing now, and Stop.
public struct LabelPill: View {
    public let state: BuddyState
    public let text: String
    public var time: Double = 0
    /// The microphone level (0...1): the bars follow it while listening.
    public var level: Double = 0
    /// The corner next to the pointer.
    public var corner: Alignment = .topLeading
    public var onStop: () -> Void

    public init(state: BuddyState, text: String, time: Double = 0, level: Double = 0, corner: Alignment = .topLeading,
                onStop: @escaping () -> Void)
    {
        self.state = state
        self.text = text
        self.time = time
        self.level = level
        self.corner = corner
        self.onStop = onStop
    }

    /// Stop means something only while there is work or listening to stop.
    static func stoppable(_ s: BuddyState) -> Bool { s != .done && s != .error }
    static let height: CGFloat = 26
    static let font = NSFont.systemFont(ofSize: 12, weight: .semibold)

    /// The tag's size before it is laid out: which side it goes to depends on it.
    static func size(state: BuddyState, text: String) -> CGSize {
        let words = (text as NSString).size(withAttributes: [.font: font]).width.rounded(.up)
        return CGSize(width: 9 + 14 + 6 + words + (stoppable(state) ? 7 + 18 + 4 : 11), height: height)
    }

    public var body: some View {
        let look = Theme.Tag.look(state)
        HStack(spacing: 0) {
            StatusMark(state: state, time: time, level: level, color: look.text)
            labelText(look.text).padding(.leading, 6)
            if Self.stoppable(state) {
                Button(action: onStop) {
                    ZStack {
                        Circle().fill(look.text.opacity(0.22))
                        RoundedRectangle(cornerRadius: 1.6).fill(look.text).frame(width: 6.5, height: 6.5)
                    }
                    .frame(width: 18, height: 18)
                    .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .padding(.leading, 7)
                .accessibilityLabel("Stop task")
            }
        }
        .padding(.leading, 9)
        .padding(.trailing, Self.stoppable(state) ? 4 : 11)
        .frame(height: Self.height)
        .background {
            let shape = TagShape(corner: corner, radius: 13)
            shape.fill(look.fill)
                .overlay(shape.stroke(look.edge, lineWidth: Theme.Accessibility.increaseContrast ? 1.5 : 1))
                .compositingGroup()
                .shadow(color: .black.opacity(0.22), radius: 5, y: 3)
        }
        .fixedSize()
        .accessibilityElement(children: .combine)
        .accessibilityLabel("2PixelPilot, \(text)")
    }

    @ViewBuilder func labelText(_ color: Color) -> some View {
        let t = Text(text).font(Font(Self.font)).lineLimit(1)
        if state == .thinking && !Theme.Motion.reduce {
            // A light passes over the words.
            let phase = time.truncatingRemainder(dividingBy: 1.1) / 1.1
            t.foregroundStyle(color.opacity(0.75)).overlay(
                LinearGradient(stops: [.init(color: .clear, location: max(0, phase - 0.25)),
                                       .init(color: color, location: phase),
                                       .init(color: .clear, location: min(1, phase + 0.25))],
                               startPoint: .leading, endPoint: .trailing)
                    .mask(t)
            )
        } else {
            t.foregroundStyle(color).contentTransition(.interpolate)
        }
    }
}

/// The mark at the start of the name tag: one shape per state, 14 pt.
struct StatusMark: View {
    let state: BuddyState
    let time: Double
    var level: Double = 0
    let color: Color

    var body: some View {
        Group {
            switch state {
            case .listening:
                // Three bars that follow the voice, and breathe when it is quiet.
                HStack(spacing: 2) {
                    ForEach(0..<3, id: \.self) { i in
                        let wave = Theme.Motion.reduce ? 0.5 : 0.5 + 0.5 * sin(time * 6 + Double(i) * 1.3)
                        let h = 4 + 9 * min(1, 0.25 * wave + level * (0.6 + 0.4 * wave))
                        Capsule().fill(color).frame(width: 2.5, height: h)
                    }
                }
            case .thinking:
                HStack(spacing: 2.5) {
                    ForEach(0..<3, id: \.self) { i in
                        let k = Theme.Motion.reduce ? 0.7 : 0.35 + 0.65 * max(0, sin(time * 5 - Double(i) * 0.9))
                        Circle().fill(color).frame(width: 3.2, height: 3.2).opacity(k)
                    }
                }
            case .working:
                Circle().trim(from: 0.1, to: 0.8)
                    .stroke(color, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                    .frame(width: 11, height: 11)
                    .rotationEffect(.degrees(Theme.Motion.reduce ? 0 : time * 360 / 0.9))
            case .waiting, .paused:
                Image(systemName: "pause.fill").font(.system(size: 9, weight: .bold)).foregroundStyle(color)
            case .error:
                Image(systemName: "exclamationmark").font(.system(size: 11, weight: .bold))
                    .foregroundStyle(color)
            case .done:
                Image(systemName: "checkmark").font(.system(size: 10.5, weight: .bold))
                    .foregroundStyle(color)
            case .idle:
                Circle().fill(color).frame(width: 6, height: 6)
            }
        }
        .frame(width: 14, height: 14)
    }
}

/// The question before a risky step: what it wants to do, why it asks,
/// how long it waits, and the two answers. Takes the name tag's place.
public struct ConfirmPill: View {
    public let summary: String
    public let remaining: Double
    public let total: Double
    public var hovering = false
    /// Hands-free is on: a spoken yes or no answers too.
    public var voice = false
    /// When the time runs out the step goes ahead (the user's setting), instead of being skipped.
    public var auto = false
    /// The corner next to the pointer.
    public var corner: Alignment = .topLeading
    public var onApprove: (BuddyModel.ConfirmSource) -> Void
    public var onCancel: () -> Void

    public init(summary: String, remaining: Double, total: Double, hovering: Bool = false, voice: Bool = false, auto: Bool = false,
                corner: Alignment = .topLeading, onApprove: @escaping (BuddyModel.ConfirmSource) -> Void, onCancel: @escaping () -> Void)
    {
        self.summary = summary
        self.remaining = remaining
        self.total = total
        self.hovering = hovering
        self.voice = voice
        self.auto = auto
        self.corner = corner
        self.onApprove = onApprove
        self.onCancel = onCancel
    }

    /// The card's words, by what happens when nobody answers.
    static func words(auto: Bool, voice: Bool, hovering: Bool, secs: Int) -> (title: String, time: String, hint: String, allow: String) {
        if auto {
            return ("Going ahead with this step", hovering ? "Paused" : "Continues in \(secs) s",
                    voice ? "Say “no” to stop it" : "Esc stops it", "Allow now")
        }
        return ("Allow this step?", hovering ? "Paused" : "Skips in \(secs) s", voice ? "Say “yes” or “no”" : "Esc cancels", "Allow")
    }

    /// "press return (the focused element is unknown)" -> the step, and why it asks.
    /// Keys read as keys ("Press Return", "Press Cmd+T"), and a pixel click
    /// names what it lands on instead of its coordinates ("Click button "Send"").
    static func parts(_ summary: String) -> (step: String, why: String?) {
        func capital(_ s: Substring) -> String { s.prefix(1).uppercased() + s.dropFirst() }
        func step(_ line: Substring) -> String {
            let words = line.split(separator: " ")
            guard words.first == "press", words.count > 1 else { return capital(line) }
            let keys = words.dropFirst().map { $0.split(separator: "+").map { capital($0) }.joined(separator: "+") }
            return "Press " + keys.joined(separator: " ")
        }
        let text = summary.trimmingCharacters(in: .whitespaces)
        let words = text.split(separator: " ")
        let pixels = words.count >= 3 && ["click", "double"].contains(String(words[0])) && Int(words[1]) != nil && Int(words[2]) != nil
        guard text.hasSuffix(")"), let open = text.range(of: " (") else {
            return (pixels ? "Click where the pointer is" : step(text[...]), nil)
        }
        let line = text[..<open.lowerBound]
        let why = text[open.upperBound..<text.index(before: text.endIndex)]
        if why.contains("focused element is unknown") {
            return (step(line), "It cannot see which field or button this lands on.")
        }
        if pixels, !why.contains(" is ") { return ("Click " + why, nil) }
        return (pixels ? "Click where the pointer is" : step(line), capital(why))
    }

    /// About the tallest it gets: which side it goes to depends on it.
    static let size = CGSize(width: 340, height: 170)

    public var body: some View {
        let secs = Int(remaining.rounded(.up))
        let parts = Self.parts(summary)
        let words = Self.words(auto: auto, voice: voice, hovering: hovering, secs: secs)
        VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 8) {
                ZStack {
                    Circle().fill(Theme.Palette.hold.opacity(0.18))
                    Image(systemName: "hand.raised.fill").font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(Theme.Palette.holdText)
                }
                .frame(width: 22, height: 22)
                Text(words.title).font(.system(size: 13, weight: .semibold)).foregroundStyle(Theme.Palette.ink)
                Spacer(minLength: 8)
                Text(words.time)
                    .font(.system(size: 11, weight: .medium).monospacedDigit()).foregroundStyle(Theme.Palette.ink2)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(parts.step).font(.system(size: 13.5, weight: .medium)).foregroundStyle(Theme.Palette.ink)
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                if let why = parts.why {
                    Text(why).font(.system(size: 11.5)).foregroundStyle(Theme.Palette.ink2)
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
            }
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.Palette.ink.opacity(0.10))
                    Capsule().fill(Theme.Palette.hold)
                        .frame(width: max(3, g.size.width * (total > 0 ? min(1, remaining / total) : 0)))
                }
            }
            .frame(height: 3)
            HStack(spacing: 8) {
                Text(words.hint)
                    .font(.system(size: 11.5, weight: .medium)).foregroundStyle(Theme.Palette.ink2)
                Spacer(minLength: 8)
                Button("Don’t allow", action: onCancel)
                    .buttonStyle(PillTextButton(color: Theme.Palette.ink, filled: true))
                    .keyboardShortcut(.cancelAction)
                // No Return shortcut: a Return still on its way from the agent's
                // own typed line must never approve. Esc still cancels.
                Button(words.allow) { onApprove(Self.buttonSource()) }
                    .buttonStyle(PillTextButton(color: .white, filled: true, tint: Theme.Palette.action))
            }
        }
        .padding(14)
        .frame(width: 340, alignment: .leading)
        .floatingSurface(TagShape(corner: corner, radius: 16), material: .regularMaterial)
        .fixedSize()
        .accessibilityElement(children: .contain)
        .accessibilityLabel(BuddyModel.confirmAnnouncement(summary: summary, seconds: secs, auto: auto))
        .accessibilityAction(named: "Cancel", onCancel)
        .accessibilityAction(named: "Do it now") { onApprove(.accessibility) }
    }

    /// A click, or a key on the focused button (full keyboard access).
    static func buttonSource() -> BuddyModel.ConfirmSource {
        switch (NSApp as NSApplication?)?.currentEvent?.type {
        case .keyDown?, .keyUp?: return .key
        default: return .click
        }
    }
}

struct PillTextButton: ButtonStyle {
    let color: Color
    let filled: Bool
    /// A filled button in this colour (the answer that goes ahead); nil: the quiet grey fill.
    var tint: Color?
    func makeBody(configuration: Configuration) -> some View {
        let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        configuration.label
            .font(Theme.Typography.label)
            .foregroundStyle(color)
            .padding(.horizontal, 12)
            .frame(height: 26)
            .background {
                if let tint {
                    shape.fill(tint.opacity(configuration.isPressed ? 0.8 : 1))
                } else {
                    shape.fill(filled ? Theme.Palette.ink.opacity(configuration.isPressed ? 0.16 : 0.09) : .clear)
                }
            }
            .contentShape(shape)
    }
}

/// The card's outline. `tailOnLeft` says which side the companion is on;
/// the card has no tail, so both sides draw the same shape.
public struct BubbleShape: Shape {
    public var tailOnLeft: Bool
    public func path(in r: CGRect) -> Path {
        Path(roundedRect: r, cornerRadius: min(Theme.Radius.bubble, r.height / 2), style: .continuous)
    }
}

/// What it heard ("You said") or what it answers, beside the companion.
public struct SpeechBubble: View {
    public let bubble: BuddyModel.Bubble
    public let time: Double
    public let tailOnLeft: Bool

    public var body: some View {
        let shown = String(bubble.text.prefix(bubble.visible(at: time)))
        let heard = bubble.style == .transcript
        VStack(alignment: .leading, spacing: 4) {
            if heard {
                HStack(spacing: 4) {
                    Image(systemName: "mic.fill").font(.system(size: 8.5, weight: .semibold))
                    Text("You said").font(.system(size: 10.5, weight: .semibold))
                }
                .foregroundStyle(Theme.Palette.ink2)
            }
            Text(shown)
                .font(heard ? .system(size: 13.5) : Theme.Typography.bubble)
                .foregroundStyle(Theme.Palette.ink)
                .lineSpacing(1.5)
                .lineLimit(6)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: 280, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.vertical, 10)
        .padding(.horizontal, 13)
        .floatingSurface(BubbleShape(tailOnLeft: tailOnLeft), material: .regularMaterial)
        .opacity(bubble.opacity(at: time))
        .offset(y: -4 * (1 - bubble.opacity(at: time)))
        .accessibilityHidden(true)
    }
}

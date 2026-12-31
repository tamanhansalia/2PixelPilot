import PixelPilotClient
import SwiftUI

/// History: tasks by day in the sidebar; the chosen task's result, totals
/// and each step in a table, with its six clocks (See, Send, Think, Act,
/// App, Check). 900 x 560.
struct HistoryView: View {
    @ObservedObject var state: AppState
    @ViewState var selection: String?
    @ViewState var query = ""

    var filtered: [TaskRecord] {
        Self.filter(state.tasks, matching: query)
    }

    private static func searchTerm(_ query: String) -> String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func filter(_ tasks: [TaskRecord], matching query: String) -> [TaskRecord] {
        let term = searchTerm(query)
        return term.isEmpty ? tasks : tasks.filter { $0.title.localizedCaseInsensitiveContains(term) }
    }

    var groups: [(String, [TaskRecord])] {
        let cal = Calendar.current
        var today: [TaskRecord] = [], yesterday: [TaskRecord] = [], earlier: [TaskRecord] = []
        for t in filtered {
            if cal.isDateInToday(t.started) { today.append(t) } else if cal.isDateInYesterday(t.started) { yesterday.append(t) } else { earlier.append(t) }
        }
        return [("Today", today), ("Yesterday", yesterday), ("Earlier", earlier)].filter { !$0.1.isEmpty }
    }

    static func detailTask(from tasks: [TaskRecord], matching query: String, selection: String?) -> TaskRecord? {
        let visible = filter(tasks, matching: query)
        return visible.first { $0.id == selection } ?? visible.first { $0.state != "active" } ?? visible.first
    }

    var body: some View {
        GlassSidebarLayout(width: 266) {
            VStack(spacing: 6) {
                SearchField(text: $query).padding(.horizontal, 10)
                List(selection: $selection) {
                    ForEach(groups, id: \.0) { g in
                        Section(g.0) {
                            ForEach(g.1) { t in row(t).tag(t.id) }
                        }
                    }
                }
                .listStyle(.sidebar)
                .scrollContentBackground(.hidden)
            }
        } detail: {
            if let t = Self.detailTask(from: state.tasks, matching: query, selection: selection) {
                detail(t)
            } else {
                ContentUnavailableView(Self.searchTerm(query).isEmpty ? "No Tasks Yet" : "No Results",
                                       systemImage: Self.searchTerm(query).isEmpty ? "clock" : "magnifyingglass",
                                       description: Text(Self.searchTerm(query).isEmpty
                                                         ? "What you ask 2PixelPilot to do shows up here."
                                                         : "No task matches your search."))
            }
        }
        .tint(P.action)
        .frame(width: 900, height: 560)
        .onAppear {
            if selection == nil { selection = Self.detailTask(from: state.tasks, matching: query, selection: nil)?.id }
        }
    }

    func row(_ t: TaskRecord) -> some View {
        HStack(spacing: 8) {
            StepGlyph(status: t.resultStatus)
            VStack(alignment: .leading, spacing: 1) {
                Text(t.title).lineLimit(1)
                Text("\(t.started.formatted(date: .omitted, time: .shortened)) · \(t.resultStatus == .waiting ? t.result : formatDuration(t.duration))")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .combine)
    }

    func detail(_ t: TaskRecord) -> some View {
        let resultSymbol = switch t.resultStatus {
        case .waiting: t.needsInput ? "questionmark.circle.fill" : "clock.fill"
        case .active: "circle.dotted"
        case .done: "checkmark.circle.fill"
        case .failed: "xmark.circle.fill"
        case .todo: "circle"
        }
        let scale = max(1, t.steps.map(\.totalMs).max() ?? 1)
        let waited = t.steps.compactMap(\.waitedMs).reduce(0, +)
        let numbered = Array(t.steps.enumerated()).map { NumberedStep(n: $0.offset + 1, step: $0.element) }
        return VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(t.title).font(.title2.weight(.semibold)).lineLimit(2)
                    Text(meta(t)).font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Copy Log") {
                    let log = t.steps.map(Self.logLine).joined(separator: "\n")
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(log, forType: .string)
                }
                Button("Replay in Dry Run") {
                    state.mode = .dryRun
                    state.ask(t.title, replay: true)  // never remembered: the title may be model text
                }
                .buttonStyle(.borderedProminent)
                // A typing request saved as its length: nothing to replay.
                .disabled(t.titleIsRedacted)
            }
            .padding(.horizontal, 20).padding(.top, 18).padding(.bottom, 14)
            Grid(horizontalSpacing: 10) {
                GridRow {
                    stat("Result", t.result, symbol: resultSymbol,
                         tint: t.landed ? P.landed : t.resultStatus == .failed ? P.cutaway : P.hold)
                    stat("Duration", String(format: "%.1f s", t.duration), symbol: "timer", tint: .secondary)
                    stat("Actions", "\(t.steps.count)", symbol: "cursorarrow.click.2", tint: .secondary)
                    stat("Waited for you", waited > 0 ? String(format: "%.1f s", waited / 1000) : "None",
                         symbol: "hand.raised", tint: waited > 0 ? P.hold : .secondary)
                }
            }
            .padding(.horizontal, 20)
            if !t.notes.isEmpty {
                Text(t.notes.joined(separator: " ")).foregroundStyle(.secondary).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20).padding(.top, 12)
            }
            HStack {
                Text("Steps").font(.headline)
                Spacer()
                legend
            }
            .padding(.horizontal, 20).padding(.top, 16).padding(.bottom, 8)
            Table(numbered) {
                TableColumn("#") { s in Text("\(s.n)").monospacedDigit().foregroundStyle(.secondary) }
                    .width(24)
                TableColumn("Action") { s in
                    VStack(alignment: .leading, spacing: 1) {
                        Text(s.step.text).lineLimit(1)
                        // The reason takes the line's place, so rows keep their height.
                        if let why = s.step.why {
                            Text(why).font(.caption).foregroundStyle(P.cutaway).lineLimit(1).help("\(why)\n\(s.step.line)")
                        } else {
                            Text(s.step.line).font(.caption.monospaced()).foregroundStyle(.secondary).lineLimit(1)
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
                .width(min: 150, ideal: 210, max: 280)
                TableColumn("") { s in
                    Image(systemName: s.step.ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                        .foregroundStyle(s.step.ok ? P.landed : P.cutaway)
                        .accessibilityLabel(s.step.ok ? "Done" : "Failed")
                }
                .width(18)
                TableColumn("Where the time went") { s in timing(s.step, scale: scale) }
                    .width(min: 110, ideal: 170)
                TableColumn("Time") { s in
                    Text(String(format: "%.2f s", s.step.totalMs / 1000)).monospacedDigit()
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                .width(56)
            }
            .tableStyle(.inset(alternatesRowBackgrounds: true))
            .padding(.horizontal, 12)
            .padding(.bottom, 12)
        }
    }

    func stat(_ label: String, _ value: String, symbol: String, tint: some ShapeStyle) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Label { Text(label) } icon: { Image(systemName: symbol).foregroundStyle(tint) }
                .font(.caption).foregroundStyle(.secondary)
            Text(value).font(.title3.weight(.semibold)).monospacedDigit()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 8).fill(.quaternary.opacity(0.5)))
        .accessibilityElement(children: .combine)
    }

    /// One step of Copy Log: the line, its time, and why it failed.
    static func logLine(_ s: Step) -> String {
        let base = "\(s.line)\t\(String(format: "%.2f s", s.totalMs / 1000))"
        return s.why.map { "\(base)\tFailed: \($0)\(s.error.map { " (\($0))" } ?? "")" } ?? base
    }

    func meta(_ t: TaskRecord) -> String {
        let cal = Calendar.current
        let day = cal.isDateInToday(t.started) ? "Today" : cal.isDateInYesterday(t.started) ? "Yesterday"
            : t.started.formatted(.dateTime.day().month(.abbreviated))
        return "\(day) at \(t.started.formatted(date: .omitted, time: .shortened)) · \(t.mode.capitalized) mode"
    }

    static let clockNames = ["See", "Send", "Think", "Act", "App", "Check"]
    static let clockColors: [Color] = [.gray, .gray.opacity(0.5), .blue, .cyan, .purple, .purple.opacity(0.45)]

    var legend: some View {
        HStack(spacing: 10) {
            ForEach(0..<6) { i in
                HStack(spacing: 4) {
                    RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[i]).frame(width: 8, height: 8)
                    Text(Self.clockNames[i])
                }
            }
            HStack(spacing: 4) {
                Hatch().frame(width: 8, height: 8).clipShape(RoundedRectangle(cornerRadius: 2))
                Text("Waited")
            }
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .accessibilityHidden(true)
    }

    /// One step's six clocks as a stacked bar, the confirmation wait hatched.
    func timing(_ s: Step, scale: Double) -> some View {
        let values = [s.see, s.send, s.think, s.act, s.app, s.check].map { $0 ?? 0 }
        return GeometryReader { geo in
            let width = geo.size.width
            HStack(spacing: 1) {
                ForEach(0..<6) { i in
                    let w = max(0, values[i] / scale * width)
                    if w > 0 {
                        if i == 3, let waited = s.waitedMs, waited > 0 {
                            let ww = min(w, waited / scale * width)
                            HStack(spacing: 0) {
                                RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[3]).frame(width: max(1, w - ww))
                                Hatch().frame(width: ww).clipShape(RoundedRectangle(cornerRadius: 2))
                            }
                        } else {
                            RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[i]).frame(width: max(1.5, w))
                        }
                    }
                }
            }
            .frame(width: width, height: 10, alignment: .leading)
            .frame(maxHeight: .infinity)
        }
        .frame(height: 28)
        .help(zip(Self.clockNames, values).map { "\($0) \(Int($1)) ms" }.joined(separator: "  "))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(String(format: "%.1f", s.totalMs / 1000)) seconds: think \(Int(s.think ?? 0)) milliseconds, act \(Int(s.act ?? 0))")
    }
}

/// A step with its place in the task, for the table's # column.
struct NumberedStep: Identifiable {
    let n: Int
    let step: Step
    var id: String { "\(n)-\(step.id)" }
}

/// Orange diagonal stripes for time spent waiting on a confirmation.
struct Hatch: View {
    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(P.hold.opacity(0.25)))
            var x: CGFloat = -size.height
            while x < size.width {
                var p = Path()
                p.move(to: CGPoint(x: x, y: size.height))
                p.addLine(to: CGPoint(x: x + size.height, y: 0))
                ctx.stroke(p, with: .color(P.hold), lineWidth: 1.6)
                x += 4
            }
        }
    }
}

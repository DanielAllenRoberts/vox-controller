import SwiftUI

/// Agents → "Coding agents": one-click setup of Vox in Claude Code and Codex (the vox-speak MCP
/// server, the vox skill, the alert hooks and, optionally, vox-control's hands on the Mac). Backed by
/// /api/agent-setup (vox/agent_setup.py).
///
/// A full-width bar across the top of the page: one summary line (state of each app + a button),
/// opening into a card per app that says exactly what's in place. Open on its own while something
/// still needs setting up; folded to the summary once everything is connected.
struct ConnectAgentsPanel: View {
    @Environment(AppModel.self) private var model
    @State private var clients: [String: AgentClient]
    @State private var expanded: Bool
    @State private var control = false
    @State private var note = true
    @State private var busy: String?
    @State private var message: (text: String, ok: Bool)?
    /// nil = not loaded yet; "" = loaded; otherwise why it couldn't load (shown, with Retry).
    @State private var loadError: String?
    private let preview: Bool

    private static let order = ["claude", "codex"]

    init(preview clients: [String: AgentClient]? = nil, expanded: Bool = false) {
        _clients = State(initialValue: clients ?? [:])
        _expanded = State(initialValue: expanded)
        _loadError = State(initialValue: clients == nil ? nil : "")
        preview = clients != nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            summary
            if expanded {
                details.padding(.top, Metrics.gap)
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(.horizontal, Metrics.page)
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.background.secondary)
        .task { if !preview { await load() } }
    }

    private var present: [(String, AgentClient)] {
        Self.order.compactMap { id in clients[id].map { (id, $0) } }
    }

    private var allReady: Bool {
        let installed = present.filter { $0.1.cli }
        return !installed.isEmpty && installed.allSatisfy { $0.1.ready }
    }

    // MARK: Summary line

    private var summary: some View {
        HStack(spacing: 12) {
            Image(systemName: allReady ? "checkmark.seal.fill" : "puzzlepiece.extension.fill")
                .font(.title2)
                .foregroundStyle(allReady ? Color.green : Color.accentColor)
                .frame(width: 28)
            VStack(alignment: .leading, spacing: 2) {
                Text(allReady ? "Your coding agents are connected to Vox" : "Connect your coding agents to Vox")
                    .font(.headline)
                Text(allReady
                     ? "They can talk to you and tell you when they need you."
                     : "Let Claude Code and Codex talk to you, tell you when they need you, and use your Mac.")
                    .font(.callout).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.tail)
            }
            Spacer(minLength: 12)
            if !expanded {
                ForEach(present, id: \.0) { _, c in ClientChip(client: c, named: true) }
            }
            Button(expanded ? "Done" : (allReady ? "Manage" : "Set Up…")) {
                withAnimation(.snappy) { expanded.toggle() }
                if expanded && loadError != "" && !preview { Task { await load() } }
            }
            .buttonStyle(.borderedProminent)
            .tint(allReady || expanded ? .secondary : .accentColor)
            .fixedSize()
        }
    }

    // MARK: Details

    @ViewBuilder private var details: some View {
        switch loadError {
        case nil:
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text("Checking what's set up…").font(.callout).foregroundStyle(.secondary)
            }
        case let err? where !err.isEmpty:
            HStack(spacing: 12) {
                Label("Couldn't check your coding agents: \(err)", systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("Restart Engine") { model.restartEngine() }
                Button("Retry") { Task { await load() } }
            }
        default:
            loadedDetails
        }
    }

    private var loadedDetails: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 12) {
                ForEach(present, id: \.0) { id, c in clientCard(id, c) }
            }
            .fixedSize(horizontal: false, vertical: true)   // cards share the tallest one's height
            HStack(spacing: 12) {
                Image(systemName: "cursorarrow.click.2").font(.title3).foregroundStyle(.secondary).frame(width: 24)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Also let agents control this Mac").font(.callout)
                    Text("They can see the screen, click and type, like Vox does. Applies the next time you set up.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Toggle("Also let agents control this Mac", isOn: $control).labelsHidden().toggleStyle(.switch)
            }
            .padding(12)
            .background(.background, in: RoundedRectangle(cornerRadius: Metrics.radius))
            .overlay(RoundedRectangle(cornerRadius: Metrics.radius).strokeBorder(.separator))
            HStack(spacing: 12) {
                Image(systemName: "doc.text").font(.title3).foregroundStyle(.secondary).frame(width: 24)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Add a Vox note to my global agent instructions").font(.callout)
                    Text("A few lines in ~/.claude/CLAUDE.md (Codex: ~/.codex/AGENTS.md) so every session introduces itself and tells you when it's done. Turn off and update to remove it.")
                        .font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                Toggle("Add a Vox note to my global agent instructions", isOn: $note).labelsHidden().toggleStyle(.switch)
            }
            .padding(12)
            .background(.background, in: RoundedRectangle(cornerRadius: Metrics.radius))
            .overlay(RoundedRectangle(cornerRadius: Metrics.radius).strokeBorder(.separator))
            Label("Or just say \u{201C}set up Vox in Claude Code\u{201D}.", systemImage: "mic")
                .font(.caption).foregroundStyle(.secondary)
            if let message {
                Label(message.text, systemImage: message.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                    .font(.callout)
                    .foregroundStyle(message.ok ? Color.green : Color.orange)
                    .textSelection(.enabled)
            }
        }
    }

    private func clientCard(_ id: String, _ c: AgentClient) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.name).font(.headline)
                Spacer()
                ClientChip(client: c)
            }
            if c.cli {
                VStack(alignment: .leading, spacing: 6) {
                    Part(ok: c.servers["vox-speak"] == true, title: "Voice", detail: "speaks to you through Vox")
                    Part(ok: c.skill, title: "Vox skill", detail: "knows when and how to speak")
                    if let h = c.hooks { Part(ok: h, title: "Alerts", detail: "\u{201C}David needs your OK\u{201D}") }
                    Part(ok: c.note == true, title: "Session note", detail: c.noteFile ?? "global instructions", optional: true)
                    Part(ok: c.servers["vox-control"] == true, title: "Mac control", detail: "optional", optional: true)
                }
                HStack {
                    Spacer()
                    if busy == id {
                        ProgressView().controlSize(.small)
                    } else {
                        let current = c.ready && (c.servers["vox-control"] == true) == control && (c.note == true) == note
                        Button(current ? "Reinstall" : (c.ready ? "Update" : "Set Up \(c.name)")) {
                            Task { await install(id) }
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(current ? .secondary : .accentColor)
                        .disabled(busy != nil)
                    }
                }
            } else {
                Text("Not on this Mac. Install \(c.name), then come back here to connect it.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(.background, in: RoundedRectangle(cornerRadius: Metrics.radius))
        .overlay(RoundedRectangle(cornerRadius: Metrics.radius).strokeBorder(.separator))
    }

    // MARK: Data

    private func load() async {
        struct R: Decodable { var clients: [String: AgentClient] }
        do {
            let r: R = try await model.api.get("agent-setup")
            guard !r.clients.isEmpty else {
                loadError = "the engine didn't report any apps. Restarting Vox usually fixes this."
                return
            }
            loadError = ""
            clients = r.clients
            expanded = !allReady && present.contains { $0.1.cli }
            control = r.clients.values.contains { $0.servers["vox-control"] == true }
            let installed = r.clients.values.filter { $0.ready }
            if !installed.isEmpty { note = installed.contains { $0.note == true } }
        } catch let e as APIClient.APIError where e.status == 404 {
            loadError = "this version of the engine doesn't have it yet. Restart the engine to pick it up."
        } catch {
            loadError = error.localizedDescription
        }
    }

    private func install(_ id: String) async {
        struct R: Decodable { var ok: Bool; var message: String; var clients: [String: AgentClient] }
        busy = id
        defer { busy = nil }
        do {
            let r: R = try await model.api.send("agent-setup", method: "POST",
                                                body: ["client": JSONValue.string(id), "control": .bool(control), "note": .bool(note)])
            message = (r.message, r.ok)
            clients = r.clients
        } catch {
            message = (error.localizedDescription, false)
        }
    }
}

/// "Claude Code · Connected" capsule.
private struct ClientChip: View {
    var client: AgentClient
    var named = false
    var body: some View {
        let (label, color): (String, Color) =
            !client.cli ? ("Not installed", .secondary)
            : client.ready ? ("Connected", .green)
            : ("Not connected", .orange)
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 7, height: 7)
            Text(named ? "\(client.name) · \(label)" : label).lineLimit(1)
        }
        .fixedSize()
        .font(.caption.weight(.medium))
        .padding(.horizontal, 9).padding(.vertical, 3)
        .background(color.opacity(0.12), in: Capsule())
        .foregroundStyle(client.cli ? color : .secondary)
        .help(client.name)
    }
}

/// One installed piece: ✓ / ○, its name, and what it does.
private struct Part: View {
    var ok: Bool
    var title: String
    var detail: String
    var optional = false
    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: ok ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(ok ? Color.green : (optional ? Color.secondary.opacity(0.6) : Color.orange))
            Text(title).font(.callout)
            Text(detail).font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct AgentClient: Codable, Hashable {
    var name: String
    var cli: Bool
    var servers: [String: Bool]
    var skill: Bool
    var hooks: Bool?
    var note: Bool?
    var noteFile: String?
    var ready: Bool
}

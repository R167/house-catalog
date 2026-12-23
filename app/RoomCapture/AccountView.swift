import SwiftUI
import UIKit

/// The first lines of the list: what is not sent, to where and by whom, and one button for all of it.
struct AccountRows: View {
    @EnvironmentObject var sender: Sender
    let unsent: [URL]                   // those that can be sent now
    let bytes: Int64
    @Binding var showCode: Bool

    var body: some View {
        Section {
            switch sender.account {
            case .signedOut:
                head("Not signed in", "\(count). Sign in to upload to the house catalog.", "person.crop.circle", .secondary)
                signInButton("Sign in")
            case .ended(let email):
                head("Signed out", "\(count). \(email.isEmpty ? "" : email + ". ")Your sign-in expired or was revoked.", "person.crop.circle.badge.exclamationmark", .yellow)
                signInButton("Sign in again")
                if !sender.queue.isEmpty { stopLine("\(sender.queue.count) waiting to upload") }
            case .notAllowed(let email, _, let page?):
                NavigationLink { AccountView() } label: { head(title, "\(email). \(Self.notYet)", "person.crop.circle.badge.exclamationmark", .yellow) }
                AllowAccess(page: page)
                problem
                if !sender.queue.isEmpty { stopLine("\(sender.queue.count) waiting to upload") }
            case .notAllowed(let email, _, nil):
                NavigationLink { AccountView() } label: { head(title, "\(email). \(Self.notIn)", "person.crop.circle.badge.exclamationmark", .yellow) }
                problem
                if !sender.queue.isEmpty { stopLine("\(sender.queue.count) waiting to upload") }
            case .signedIn(let email):
                NavigationLink { AccountView() } label: { head(title, email, icon.0, icon.1) }
                if sender.hold == .house || unsent.contains(where: { !sender.isQueued($0.lastPathComponent) }) { UploadTo(elsewhere: unsent.count { u in !sender.isQueued(u.lastPathComponent) && sender.house(of: u.lastPathComponent).map { $0.id != sender.target?.id } ?? false }) }
                action
                problem
            }
        }
    }

    static let notYet = "This app isn\u{2019}t allowed to use the catalog yet."
    static let notIn = "Ask the house owner for access."

    /// "2 not uploaded" or "All 5 uploaded"
    private var count: String { sender.ids.isEmpty ? "Nothing to upload" : sender.notSent + sender.lost == 0 ? (sender.ids.count == 1 ? "1 uploaded" : "All \(sender.ids.count) uploaded") : sender.left }

    private var title: String {
        if sender.going { return "Uploading \(sender.done + 1) of \(sender.done + sender.queue.count)" }
        return count
    }

    /// Green only when there is nothing left to send.
    private var icon: (String, Color) {
        if sender.ids.isEmpty { return ("tray", .secondary) }
        if sender.notSent == 0, sender.lost > 0 { return ("exclamationmark.triangle.fill", .yellow) }
        if sender.notSent == 0 { return ("checkmark.circle.fill", .green) }
        if case .catalog? = sender.hold { return ("exclamationmark.arrow.triangle.2.circlepath", .yellow) }
        return ("arrow.up.circle", .orange)
    }

    private func head(_ title: String, _ text: String, _ icon: String, _ color: Color) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).font(.title).foregroundStyle(color).frame(width: 40).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) { Text(title).font(.headline); Text(text).font(.caption).foregroundStyle(.secondary) }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var problem: some View {
        if let p = sender.problem { Label(p, systemImage: "exclamationmark.triangle.fill").font(.subheadline).foregroundStyle(.yellow) }
    }

    private func big(_ title: String, busy: Bool = false, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack { Text(title).font(.headline).multilineTextAlignment(.center); if busy { ProgressView().padding(.leading, 4) } }.frame(maxWidth: .infinity, minHeight: 36)
        }
        .buttonStyle(.borderedProminent).buttonBorderShape(.roundedRectangle(radius: 18)).tint(.orange).foregroundStyle(.black)
    }

    @ViewBuilder private func signInButton(_ title: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("On the next page, tap Register to connect this app.").font(.subheadline)
            big(title, busy: sender.signingIn) { sender.signIn() }.disabled(sender.signingIn)
        }
        problem
        if sender.problem != nil, !sender.signingIn { Button("Sign in with a code") { showCode = true }.font(.subheadline) }
    }

    private func stopLine(_ text: String) -> some View {
        HStack {
            Text(text).font(.subheadline)
            Spacer()
            Button("Stop") { sender.stop() }.buttonStyle(.bordered)
        }
    }

    @ViewBuilder private var action: some View {
        switch sender.hold {
        case nil where !sender.queue.isEmpty: stopLine("Keep the app open")
        case .catalog(let why)?:
            stopLine("\(why) Retrying while the app is open.")
            Button("Retry now") { sender.tryNow() }.font(.subheadline)
        case .wifi?: stopLine("Waiting for Wi-Fi. Keep the app open to continue automatically.")
        case .walk?: stopLine("Paused during the walk")
        case .house?: stopLine("Waiting for you to choose a house")
        case .restart?: big("Resume upload (\(sender.queue.count))") { sender.goOn() }
        default:
            if !unsent.isEmpty { big("Upload\(sender.ids.count > 1 && unsent.count > 1 ? " all \(unsent.count)" : "") (\(ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)))") { sender.send(unsent) } }
        }
    }
}

/// To the page where the person lets this phone in themselves. Sender asks again when they come back.
private struct AllowAccess: View {
    @EnvironmentObject var sender: Sender
    let page: URL

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("On the next page, choose \(sender.config.catalog.host ?? "") and tap Save. Then come back here.").font(.subheadline)
            Link(destination: page) { Text("Allow access").font(.headline).frame(maxWidth: .infinity, minHeight: 36) }
                .buttonStyle(.borderedProminent).buttonBorderShape(.roundedRectangle(radius: 18)).tint(.orange).foregroundStyle(.black)
        }
    }
}

struct AccountView: View {
    @EnvironmentObject var sender: Sender
    @EnvironmentObject var engine: Engine
    @Environment(\.dismiss) private var dismiss
    @State private var asking = false
    @State private var checking = false
    @State private var refused = false              // it was asked just now, and it is still no
    @State private var held: [String] = []          // what the catalog confirmed to have
    @State private var checked = false              // it was asked, and answered
    @State private var said: String?

    var body: some View {
        List {
            if case .notAllowed(_, _, let page?) = sender.account {
                Section {
                    Text(AccountRows.notYet).font(.headline)
                    AllowAccess(page: page)
                    again
                }
            } else if case .notAllowed(let email, let pattern, nil) = sender.account {
                let host = sender.config.catalog.host ?? ""
                Section {
                    Text(AccountRows.notIn).font(.headline)
                    ShareLink(item: "Please grant my iPhone access to the house catalog, so I can upload room captures.\n\nAccount: \(email)\nAdd a grant at \(sender.config.issuer.absoluteString)\nPrincipal: \(pattern)\nHost: \(host)") { Label("Request access", systemImage: "square.and.arrow.up") }
                    again
                    DisclosureGroup("Details") {
                        LabeledContent("Principal") { Text(pattern).font(.footnote.monospaced()).textSelection(.enabled) }
                        LabeledContent("Host") { Text(host).font(.footnote.monospaced()).textSelection(.enabled) }
                    }
                }
                Section { Link("Grant access", destination: sender.config.issuer) } header: { Text("For the owner") } footer: { Text("Add a grant with the principal and host from Details.") }
            }
            Section {
                LabeledContent("Account", value: sender.account.email ?? "")
                LabeledContent("Catalog", value: sender.config.catalog.host ?? "")
                if let e = sender.expires { LabeledContent("Expires if unused", value: e.formatted(date: .abbreviated, time: .omitted)) }
            } footer: { Text("Uploaded captures stay on this iPhone until you delete them.") }
            if !sender.sites.isEmpty {
                Section {
                    NavigationLink { SettingsView() } label: { LabeledContent("Default house", value: DefaultHouse.value(sender)) }
                } footer: { Text("To move an uploaded capture to another house, open it in the catalog.") }
            }
            if held.isEmpty, !others.isEmpty, checked { Section {} footer: { Text(others.trimmingCharacters(in: .whitespaces)) } }
            if !held.isEmpty {
                Section {
                    Button("Delete uploaded captures", role: .destructive) { recheck() }.disabled(checking)
                } footer: { Text("The catalog has \(held.count == 1 ? "a complete, readable copy of 1 capture" : "complete, readable copies of \(held.count) captures"). \(held.count == 1 ? "It" : "They") will be deleted from this iPhone only.\(others)") }
            }
            if let said { Text(said).font(.subheadline) }
            Section {
                Button("Sign out", role: .destructive) { asking = true }
            } footer: { Text("Signing out doesn\u{2019}t revoke this iPhone\u{2019}s access. To revoke it, open Manage access and revoke \(sender.config.machine):\(sender.config.program) under Agents.") }
            Section { Link("Manage access", destination: sender.config.issuer) }
        }
        .navigationTitle("Account").navigationBarTitleDisplayMode(.inline)
        .task(id: sender.ids) {
            if !sender.going { await sender.checkAccess() }
            let now = await sender.confirmed()
            (held, checked) = (now ?? [], now != nil)
        }
        .onChange(of: sender.account) { _, a in if a.email == nil { dismiss() } else if case .ended = a { dismiss() } }
        .confirmationDialog("Sign out?", isPresented: $asking, titleVisibility: .visible) {
            if sender.notSent > 0, sender.account.ready { Button(sender.notSent == 1 ? "Upload it first" : "Upload them first") { sender.send(Engine.sessions().filter { !engine.finishing.contains($0.lastPathComponent) }); dismiss() } }
            Button("Sign out", role: .destructive) { sender.signOut() }
        } message: { Text(warning) }
    }

    @ViewBuilder private var again: some View {
        Button { check() } label: { HStack { Text("Check again"); if checking { ProgressView().padding(.leading, 4) } } }.disabled(checking)
        if checking {} else if let p = sender.problem { Text(p).font(.subheadline).foregroundStyle(.yellow) }
        else if refused { Text("Access not granted yet").font(.subheadline).foregroundStyle(.yellow) }
    }

    /// Sent, and not among those that can go.
    private var others: String {
        let n = sender.ids.count { sender.sent($0) != nil && !held.contains($0) }
        return n == 0 ? "" : " \(n) uploaded capture\(n == 1 ? "" : "s") will stay, because the catalog didn\u{2019}t confirm a complete, readable copy."
    }

    private func captures(_ n: Int) -> String { n == 1 ? "1 capture" : "\(n) captures" }

    /// What stays behind, for whoever gives the phone away.
    private var warning: String {
        let n = sender.notSent, all = sender.ids.count
        let unsent = n == 0 ? "" : "\(captures(n)) \(n == 1 ? "isn\u{2019}t" : "aren\u{2019}t") uploaded. ", lost = sender.lost == 0 ? "" : "\(sender.lost) uploaded capture\(sender.lost == 1 ? " is" : "s are") damaged in the catalog. "
        return unsent + lost + (all == 0 ? "There are no captures on this iPhone." : all == 1 ? "It stays on this iPhone, and anyone using it can open it." : "All \(all) stay on this iPhone, and anyone using it can open them.")
    }

    private func check() { checking = true; refused = false; Task { await sender.checkAccess(); checking = false; refused = true } }

    /// What was confirmed when this page opened may have changed since.
    private func recheck() {
        checking = true
        Task {
            let chosen = held, others = await sender.deleteUploaded(chosen)
            (checking, held, said) = (false, [], others)
        }
    }
}

/// For when the login page cannot answer to the app by itself.
struct CodeSignIn: View {
    @EnvironmentObject var sender: Sender
    @Environment(\.dismiss) private var dismiss
    @State private var attempt: LoginAttempt?
    @State private var code = ""
    @State private var wrong: String?
    @State private var busy = false

    var body: some View {
        NavigationStack {
            List {
                Section("1. Get a code") {
                    Text("Check that the page shows \(Text(attempt?.check ?? "").bold().monospaced()). Tap Register, copy the code, then close the page.").font(.subheadline)
                    Button("Open sign-in page") { if let attempt { sender.openCodePage(attempt) } }
                }
                Section("2. Enter the code") {
                    HStack {
                        SecureField("Code", text: $code).textContentType(.oneTimeCode).textInputAutocapitalization(.never).autocorrectionDisabled()
                        PasteButton(payloadType: String.self) { s in if let s = s.first { Task { @MainActor in code = s } } }.labelStyle(.titleOnly)
                    }
                    if let wrong { Label(wrong, systemImage: "exclamationmark.triangle.fill").font(.subheadline).foregroundStyle(.yellow) }
                    Button { finish() } label: { HStack { Text("Sign in"); if busy { ProgressView().padding(.leading, 4) } } }.disabled(code.isEmpty || busy)
                }
            }
            .navigationTitle("Sign in with a code").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Cancel") { dismiss() } }
        }
        .onAppear { if attempt == nil { attempt = sender.startCode() } }
    }

    private func finish() {
        guard let attempt else { return }
        busy = true
        Task {
            wrong = await sender.finishCode(attempt, code)
            busy = false
            code = ""
            if wrong == nil { dismiss() } else { self.attempt = sender.startCode() }       // a code that was tried is spent
        }
    }
}

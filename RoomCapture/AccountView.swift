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
                head("Not signed in", "\(count) Sign in to send captures to the house catalog.", "person.crop.circle", .secondary)
                signInButton("Sign in")
            case .ended(let email):
                head("Signed out by the login page", "\(count) \(email.isEmpty ? "" : email + ". ")The sign-in was cancelled, or not used for a month. Nothing is lost: sign in again and go on.", "person.crop.circle.badge.exclamationmark", .yellow)
                signInButton("Sign in again")
                if !sender.queue.isEmpty { stopLine(sender.queue.count == 1 ? "1 goes on after that." : "\(sender.queue.count) go on after that.") }
            case .notAllowed(let email, _):
                NavigationLink { AccountView() } label: { head(title, "\(email). \(Self.notIn)", "person.crop.circle.badge.exclamationmark", .yellow) }
                problem
                if !sender.queue.isEmpty { stopLine(sender.queue.count == 1 ? "1 goes on after that." : "\(sender.queue.count) go on after that.") }
            case .signedIn(let email):
                NavigationLink { AccountView() } label: { head(title, "\(email), to \(sender.several ? sender.house?.name ?? "a house you choose when you send" : "the house catalog")", icon.0, icon.1) }
                action
                problem
            }
        }
    }

    static let notIn = "Ask the owner of the house to let this phone in."

    /// "2 not sent." or "All 5 sent."
    private var count: String { sender.ids.isEmpty ? "Nothing to send yet." : sender.notSent + sender.lost == 0 ? (sender.ids.count == 1 ? "1 sent." : "All \(sender.ids.count) sent.") : sender.left + "." }

    private var title: String {
        if sender.going { return "Sending \(sender.done + 1) of \(sender.done + sender.queue.count)" }
        return String(count.dropLast())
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
            Text("The page will ask to register an agent. That is this app.").font(.subheadline)
            big(title, busy: sender.signingIn) { sender.signIn() }.disabled(sender.signingIn)
        }
        problem
        if sender.problem != nil, !sender.signingIn { Button("Sign in with a code instead") { showCode = true }.font(.subheadline) }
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
        case nil where !sender.queue.isEmpty: stopLine("Keep the app open.")
        case .catalog(let why)?:
            stopLine("Waiting for the catalog. \(why) It tries again by itself while the app is open.")
            Button("Try now") { sender.tryNow() }.font(.subheadline)
        case .walk?: stopLine("Waits until the walk is saved.")
        case .house?: stopLine("Which house is it for?")
        case .restart?: big("Go on sending \(sender.queue.count)") { sender.goOn() }
        default:
            if !unsent.isEmpty { big("Send\(sender.ids.count > 1 && unsent.count > 1 ? " all \(unsent.count)" : "") (\(ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)))") { sender.send(unsent) } }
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
            if case .notAllowed(let email, let pattern) = sender.account {
                let host = sender.config.catalog.host ?? ""
                Section {
                    Text(AccountRows.notIn).font(.headline)
                    ShareLink(item: "Please let my iPhone send room captures to the house catalog.\n\nI am \(email). On \(sender.config.issuer.absoluteString) it needs a grant:\nPrincipal: \(pattern)\nHost: \(host)") { Label("Send them the request", systemImage: "square.and.arrow.up") }
                    Button { check() } label: { HStack { Text("Check again"); if checking { ProgressView().padding(.leading, 4) } } }.disabled(checking)
                    if checking {} else if let p = sender.problem { Text(p).font(.subheadline).foregroundStyle(.yellow) }
                    else if refused { Text("Not yet. Checked just now.").font(.subheadline).foregroundStyle(.yellow) }
                    DisclosureGroup("Details") {
                        LabeledContent("Principal") { Text(pattern).font(.footnote.monospaced()).textSelection(.enabled) }
                        LabeledContent("Host") { Text(host).font(.footnote.monospaced()).textSelection(.enabled) }
                    }
                }
                Section { Link("Open the access page", destination: sender.config.issuer) } header: { Text("If you are the owner") } footer: { Text("Add a grant there with the principal and the host under Details.") }
            }
            Section {
                LabeledContent("Signed in as", value: sender.account.email ?? "")
                LabeledContent("Sends to", value: sender.config.catalog.host ?? "")
                if let e = sender.expires { LabeledContent("Ends if not used by", value: e.formatted(date: .abbreviated, time: .omitted)) }
            } footer: { Text("Nothing is sent until you tap Send. What was sent stays on this phone until you delete it.") }
            if sender.sites.count > 1 {
                Section {
                    Picker("House", selection: .init(get: { sender.house?.id }, set: { id in sender.choose(sender.sites.first { $0.id == id }) })) {
                        Text("Ask").tag(String?.none)
                        ForEach(sender.sites) { Text($0.name).tag(String?.some($0.id)) }
                    }
                } header: { Text("Captures go to") } footer: { Text("This is for the next ones. To move one that was sent, tap it in the list.") }
            }
            if held.isEmpty, !others.isEmpty, checked { Section {} footer: { Text(others.trimmingCharacters(in: .whitespaces)) } }
            if !held.isEmpty {
                Section {
                    Button("Delete the sent ones", role: .destructive) { recheck() }.disabled(checking)
                } footer: { Text("The catalog confirmed just now that it holds \(held.count == 1 ? "1 capture" : "\(held.count) captures") exactly as sent, and can read \(held.count == 1 ? "it" : "them"). This deletes \(held.count == 1 ? "it" : "them") from this phone only.\(others)") }
            }
            if let said { Text(said).font(.subheadline) }
            Section {
                Button("Sign out", role: .destructive) { asking = true }
            } footer: { Text("Signing out makes this phone forget its sign-in. To cancel it at the login page as well, for a lost phone say, open the access page and revoke \(sender.config.machine):\(sender.config.program) under Agents.") }
            Section { Link("Open the access page", destination: sender.config.issuer) }
        }
        .navigationTitle("House catalog").navigationBarTitleDisplayMode(.inline)
        .task(id: sender.ids) {
            if !sender.going { await sender.checkAccess() }
            let now = await sender.confirmed()
            (held, checked) = (now ?? [], now != nil)
        }
        .onChange(of: sender.account) { _, a in if a.email == nil { dismiss() } else if case .ended = a { dismiss() } }
        .confirmationDialog("Sign out on this phone?", isPresented: $asking, titleVisibility: .visible) {
            if sender.notSent > 0, sender.account.ready { Button(sender.notSent == 1 ? "Send it first" : "Send them first") { sender.send(Engine.sessions().filter { !engine.finishing.contains($0.lastPathComponent) }); dismiss() } }
            Button("Sign out", role: .destructive) { sender.signOut() }
        } message: { Text(warning) }
    }

    /// Sent, and not among those that can go.
    private var others: String {
        let n = sender.ids.count { sender.sent($0) != nil && !held.contains($0) }
        return n == 0 ? "" : " \(captures(n)) that \(n == 1 ? "was" : "were") sent \(n == 1 ? "stays" : "stay"): the catalog did not confirm that it has \(n == 1 ? "it" : "them") and can read \(n == 1 ? "it" : "them")."
    }

    private func captures(_ n: Int) -> String { n == 1 ? "1 capture" : "\(n) captures" }

    /// What stays behind, for whoever gives the phone away.
    private var warning: String {
        let n = sender.notSent, all = sender.ids.count
        let unsent = n == 0 ? "" : "\(captures(n)) \(n == 1 ? "has" : "have") not been sent. ", lost = sender.lost == 0 ? "" : "The catalog cannot read \(sender.lost == 1 ? "1 that was" : "\(sender.lost) that were") sent. "
        return unsent + lost + (all == 0 ? "There are no captures on this phone." : all == 1 ? "It stays on this phone, and whoever has it can open it." : "All \(all) stay on this phone, and whoever has it can open them.")
    }

    private func check() { checking = true; refused = false; Task { await sender.checkAccess(); checking = false; refused = true } }

    /// What was confirmed when this page opened may have changed since.
    private func recheck() {
        checking = true
        Task {
            let now = await sender.confirmed(), chosen = held
            checking = false
            held = []
            guard let now else { said = "The catalog could not be asked, so nothing was deleted."; return }
            let gone = chosen.filter(now.contains), stay = chosen.count - gone.count
            if !gone.isEmpty { sender.deleteConfirmed(gone) }
            said = stay == 0 ? nil : "\(gone.isEmpty ? "Nothing was deleted. " : "")\(captures(stay)) \(stay == 1 ? "stays" : "stay"): the catalog did not confirm just now that it has \(stay == 1 ? "it" : "them") and can read \(stay == 1 ? "it" : "them")."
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
                    Text("On the page, check that it shows \(Text(attempt?.check ?? "").bold().monospaced()), tap Register, copy the code and close the page. Where the page says terminal, it means this app.").font(.subheadline)
                    Button("Open the login page") { if let attempt { sender.openCodePage(attempt) } }
                }
                Section("2. Paste it here") {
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

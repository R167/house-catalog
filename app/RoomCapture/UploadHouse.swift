import SwiftUI

/// Where Upload sends to, above its button: the first thing to see. With several houses it opens the choice, for these uploads only.
struct UploadTo: View {
    @EnvironmentObject var sender: Sender
    let elsewhere: Int                  // not uploaded yet, and meant for another house since Upload was tapped for them

    private var asks: Bool { sender.hold == .house || sender.target == nil && !sender.sites.isEmpty }

    var body: some View {
        if sender.sites.count > 1 || asks {
            Menu {
                ForEach(sender.sites) { s in
                    Button { sender.choose(s) } label: { if s.id == sender.target?.id, !asks { Label(s.name, systemImage: "checkmark") } else { Text(s.name) } }
                }
            } label: { row }
        } else { row }
    }

    private var row: some View {
        HStack(spacing: 12) {
            Image(systemName: "house.fill").font(.title2).foregroundStyle(asks ? .yellow : .orange).frame(width: 40).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text("Upload to").font(.subheadline).foregroundStyle(Color.secondary)
                Text(asks ? "Choose a house" : sender.target?.name ?? "House not loaded yet").font(.title2.bold()).foregroundStyle(asks ? Color.yellow : .primary)
                if let note { Text(note).font(.caption).foregroundStyle(sender.gone == nil ? Color.secondary : .yellow) }
                if elsewhere > 0 { Text("\(elsewhere) capture\(elsewhere == 1 ? " goes" : "s go") to another house, shown below.").font(.caption).foregroundStyle(.yellow) }
            }
            .multilineTextAlignment(.leading)
            Spacer(minLength: 0)
            if sender.sites.count > 1 || asks { Image(systemName: "chevron.up.chevron.down").foregroundStyle(Color.secondary).accessibilityHidden(true) }
        }
        .contentShape(.rect).accessibilityElement(children: .combine)
    }

    private var note: String? {
        if let g = sender.gone { return "\(g.name) is no longer shared with you." }
        if !asks, let p = sender.pick, p.id != sender.house?.id { return sender.house.map { "For these uploads only. Default: \($0.name)" } ?? "For these uploads only" }
        return nil
    }
}

struct UploadSettings: View {
    @EnvironmentObject var sender: Sender
    @AppStorage(Setting.wifiOnly.rawValue) private var wifiOnly = Setting.wifiOnly.isOnAtFirst

    var body: some View {
        Section { DefaultHouse() } header: { Text("Uploads") } footer: {
            if sender.defaultGone { Text("\(sender.house?.name ?? "") is no longer shared with you. Until you choose another house, the app asks at each upload.") }
            else if sender.sites.count > 1 { Text("You can choose another house when you upload.") }
        }
        .task { await sender.readHouses() }
        Section { Toggle("Upload on Wi-Fi only", isOn: $wifiOnly).onChange(of: wifiOnly) { sender.networkChanged() } } footer: { Text("A personal hotspot doesn\u{2019}t count as Wi-Fi.") }
    }
}

/// The one place where it is set.
struct DefaultHouse: View {
    @EnvironmentObject var sender: Sender

    var body: some View {
        if sender.sites.count > 1 || sender.defaultGone {
            Picker("Default house", selection: .init(get: { sender.house?.id }, set: { id in if id != sender.house?.id { sender.setDefault(sender.sites.first { $0.id == id }) } })) {
                Text("Ask when uploading").tag(String?.none)
                ForEach(sender.sites) { Text($0.name).tag(String?.some($0.id)) }
                if sender.defaultGone, let h = sender.house { Text("\(h.name) (not shared)").tag(String?.some(h.id)) }
            }
        } else { LabeledContent("Default house", value: Self.value(sender)) }
    }

    @MainActor static func value(_ sender: Sender) -> String {
        if sender.defaultGone { return "Not shared any more" }
        if let h = sender.house { return h.name }
        if sender.sites.isEmpty { return sender.account.ready ? "Not loaded yet" : "Sign in to see it" }
        return sender.sites.count == 1 ? sender.sites[0].name : "Ask when uploading"
    }
}

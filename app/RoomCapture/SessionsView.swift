import ImageIO
import QuickLook
import SwiftUI
import UIKit

struct SessionsView: View {
    @EnvironmentObject var engine: Engine
    @EnvironmentObject var sender: Sender
    @State private var showCode = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var size
    @State private var rows: [Row] = []
    @State private var exporting: String?
    @State private var progress = 0.0
    @State private var shared: Shared?
    @State private var problem: String?
    @State private var looking: URL?
    @State private var renaming: Row?
    @State private var typed = ""
    @State private var which = false
    @Environment(\.openURL) private var openURL

    struct Row: Identifiable { var id: String; var url: URL; var stills: Int; var bytes: Int64; var cut: Bool; var preview: URL?; var thumb: UIImage?; var words: PhotoWords? }
    struct Shared: Identifiable { let urls: [URL]; var id: [URL] { urls } }
    static let exports = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("exports")

    var body: some View {
        NavigationStack {
            List {
                AccountRows(unsent: unsent.map(\.url), bytes: unsent.reduce(0) { $0 + $1.bytes }, showCode: $showCode)
                if rows.isEmpty { ContentUnavailableView("No captures yet", systemImage: "camera.viewfinder").listRowBackground(Color.clear) }
                ForEach(rows) { row in HStack(spacing: 12) {
                    Button { looking = row.preview } label: {
                        if let t = row.thumb { Image(uiImage: t).resizable().scaledToFill() }
                        else { Image(systemName: "photo").foregroundStyle(.secondary) }
                    }
                    .buttonStyle(.borderless).frame(width: 84, height: 112).background(.quaternary).clipShape(.rect(cornerRadius: 8))
                    .disabled(row.preview == nil).accessibilityLabel("View \(full(row))")
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Button { typed = sender.names.given[row.id] ?? made(row)?.plain ?? ""; renaming = row } label: {
                                Text("\(name(row) ?? (walk(row) ? "Walk" : Self.title(row.id))) \(Text(Image(systemName: "pencil")).font(.caption).foregroundStyle(.secondary))").font(.headline).multilineTextAlignment(.leading)
                                    .lineLimit(sender.names.given[row.id] != nil || !walk(row) || size.isAccessibilitySize ? nil : 1).minimumScaleFactor(0.75)
                            }
                            .buttonStyle(.borderless).foregroundStyle(.primary).accessibilityLabel(name(row) ?? Self.title(row.id)).accessibilityHint(guessed(row) ? "Confirms or changes the suggested name" : "Changes the name")
                            if sender.unnamed.contains(row.id) { ProgressView().controlSize(.small).frame(width: 20, height: 20).accessibilityLabel("Naming") }
                        }
                        if name(row) != nil || walk(row) { Text(name(row) == nil ? Self.when(row.id) ?? row.id : Self.title(row.id)).font(.caption).foregroundStyle(.secondary) }
                        // The line is there before the name is, so that the row keeps its height.
                        if let things = made(row)?.captured ?? (sender.unnamed.contains(row.id) ? " " : nil) { Text(things).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                        Text("\(row.stills) photo\(row.stills == 1 ? "" : "s"), \(ByteCountFormatter.string(fromByteCount: row.bytes, countStyle: .file))\(row.cut ? ", interrupted" : "")")
                            .font(.caption).foregroundStyle(.secondary)
                        if let words = row.words { WordsLines(words: words, dir: row.url, name: full(row), mayChange: { sender.sent(row.id) == nil && !busy(row) }, changed: load) }
                        status(row)
                    }
                    Spacer(minLength: 0)
                    if engine.finishing.contains(row.id) { ProgressView() }
                    else if exporting == row.id { ProgressView(value: progress).frame(width: 60) }
                    else {
                        Button { export(row) } label: { Image(systemName: "square.and.arrow.up").font(.title3) }
                            .buttonStyle(.borderless).disabled(exporting != nil).accessibilityLabel("Share \(full(row))")
                    }
                }
                .swipeActions { Button("Delete") { if sender.delete(row.id) { withAnimation { rows.removeAll { $0.id == row.id } } } }.tint(.red).disabled(busy(row)) } }
            }
            .navigationTitle("Captures")
            .toolbar { Button("Done") { dismiss() } }
        }
        .safeAreaInset(edge: .bottom) { if let b = sender.bar { DeletedBar(bar: b).transition(.move(edge: .bottom).combined(with: .opacity)) } }
        .animation(.default, value: sender.bar)
        .onAppear { sender.looking = true; which = sender.hold == .house; load() }
        .onDisappear { sender.looking = false; sender.finishDeletion() }
        .task(id: sender.account.ready) { await sender.readHouses(); await sender.lookAtSent() }
        .onChange(of: engine.finishing) { load() }
        .onChange(of: sender.ids) { load() }
        .onChange(of: sender.hold) { _, h in which = h == .house }
        .sheet(item: $shared) { s in ShareSheet(urls: s.urls) }      // kept until the next export or launch: AirDrop may still be reading it
        .sheet(isPresented: $showCode) { CodeSignIn() }
        .confirmationDialog(missing.map { "\($0) is no longer shared with you" } ?? "Choose a house", isPresented: $which, titleVisibility: .visible) {
            ForEach(sender.sites) { s in Button(s.name) { sender.choose(s) } }
        } message: { Text("For \(sender.undecided.count == 1 ? "1 capture" : "\(sender.undecided.count) captures"). \(sender.house == nil ? "To skip this question, set a default house in Settings." : "Your default house stays the same.")") }
        .quickLookPreview($looking)
        .alert("Rename", isPresented: .init(get: { renaming != nil }, set: { if !$0 { renaming = nil } }), presenting: renaming) { row in
            TextField("Name", text: $typed)
            Button("Save") { if guessed(row) || typed != made(row)?.plain { sender.rename(row.id, typed) } }
            Button("Cancel", role: .cancel) {}
        } message: { row in
            if guessed(row) { Text("This room is a guess.\(sender.sent(row.id) == nil ? "" : " The name in the catalog won\u{2019}t change.")") }
            else if sender.sent(row.id) != nil { Text("The name in the catalog won\u{2019}t change.") }
        }
        .alert("Couldn\u{2019}t share", isPresented: .init(get: { problem != nil }, set: { if !$0 { problem = nil } })) {} message: { Text(problem ?? "") }
    }

    private func name(_ row: Row) -> String? { sender.names.name(row.id) }
    private func made(_ row: Row) -> Title? { sender.names.made[row.id] }
    private func guessed(_ row: Row) -> Bool { sender.names.given[row.id] == nil && made(row)?.guessed == true && made(row)?.plain != nil }
    private func walk(_ row: Row) -> Bool { row.id.contains("-walk") }
    /// For VoiceOver: several walks may have the same name.
    private func full(_ row: Row) -> String { Self.title(row.id) + (name(row).map { ", \($0)" } ?? "") }

    private var unsent: [Row] { rows.filter { sender.sent($0.id) == nil && !engine.finishing.contains($0.id) } }

    /// Not while it is being sent or waits for it: Stop comes first.
    private func busy(_ row: Row) -> Bool { engine.finishing.contains(row.id) || exporting == row.id || sender.isQueued(row.id) }

    /// Not sent, waiting and for what, sending, sent and to where, or why it was not.
    @ViewBuilder private func status(_ row: Row) -> some View {
        if let s = sender.sent(row.id), s.away == true, !sender.isQueued(row.id) {
            // No link: the catalog would not show it.
            Text("\(Image(systemName: "checkmark.circle.fill")) Uploaded, \(s.code)").font(.caption).foregroundStyle(.green)
            Text("Moved to a house that isn\u{2019}t shared with you.").font(.caption).foregroundStyle(.secondary)
        } else if let s = sender.sent(row.id), !sender.isQueued(row.id) {
            let good = s.read != .nothing && s.read != .part, text = s.moved == true ? "Already in \(s.house ?? "another house"), \(s.code)" : s.house != nil ? "Uploaded to \(s.house!), \(s.code)" : "Uploaded, \(s.code)"
            Button { openURL(sender.config.catalog.appendingPathComponent("e/\(s.id)")) } label: {
                Text("\(Image(systemName: good ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")) \(Text(text).underline())").font(.caption).multilineTextAlignment(.leading).frame(minHeight: 32, alignment: .leading)
            }
            .buttonStyle(.borderless).tint(good ? .green : .yellow).accessibilityLabel(text).accessibilityHint("Opens in the catalog")
            if s.lost {
                Text("The uploaded file is damaged. Keep this copy and upload it again.").font(.caption).foregroundStyle(.yellow)
                if let why = s.why { Text("Not uploaded again. \(why)").font(.caption).foregroundStyle(.yellow) }
                Button("Upload again") { sender.sendAgain(row.url) }
                    .buttonStyle(.bordered).tint(.orange).disabled(sender.signingIn || exporting == row.id)
                    .accessibilityLabel("Upload again, \(full(row))")
            } else if !good {
                // It was read back before it went, so another zip would be the same.
                Text("The catalog can\u{2019}t read all of it. Keep this copy.").font(.caption).foregroundStyle(.yellow)
            }
        } else if sender.isSending(row.id) {
            switch sender.step {
            case .packing(let p): ProgressView(value: p) { Text("Preparing\(to(row))").font(.caption) }
            case .sending(let p): ProgressView(value: p) { Text("Uploading\(to(row)), \(Int(p * 100))%").font(.caption).monospacedDigit() }
            case .filing: ProgressView(value: 1) { Text("Processing").font(.caption) }
            }
        } else if sender.isQueued(row.id) {
            Text(waiting(row)).font(.caption).foregroundStyle(sender.hold == nil || sender.hold == .walk || sender.hold == .wifi ? Color.secondary : .yellow)
        } else if !engine.finishing.contains(row.id) {
            if let why = sender.failed(row.id) { Text("Not uploaded\(to(row)). \(why)").font(.caption).foregroundStyle(.yellow) }
            else if let h = sender.house(of: row.id) { Text("Not uploaded yet. Goes to \(h.name).").font(.caption).foregroundStyle(.secondary) }
            Button(sender.failed(row.id) == nil ? "Upload" : "Try again") { sender.send([row.url]) }
                .buttonStyle(.bordered).tint(.orange).disabled(sender.signingIn || exporting == row.id)
                .accessibilityLabel("Upload \(full(row))")
            if let h = sender.house(of: row.id), sender.sites.contains(where: { $0.id != h.id }) {
                Menu("Change house") { ForEach(sender.sites.filter { $0.id != h.id }) { s in Button(s.name) { sender.choose(s, for: row.id) } } }.font(.caption).frame(minHeight: 32)
            }
        }
    }

    private func to(_ row: Row) -> String { sender.house(of: row.id).map { " to \($0.name)" } ?? "" }
    /// The house that captures were meant for, when it is that one that is gone.
    private var missing: String? {
        let names = Set(sender.undecided.map { sender.house(of: $0.lastPathComponent)?.name ?? "" })
        return names.count == 1 ? names.first.flatMap { $0.isEmpty ? nil : $0 } : nil
    }

    private func waiting(_ row: Row) -> String {
        let goes = sender.house(of: row.id).map { ". Goes to \($0.name)." } ?? ""
        switch sender.hold {
        case nil, .restart?: return "Waiting to upload\(to(row))"
        case .catalog?: return "Waiting for the catalog\(goes)"
        case .wifi?: return "Waiting for Wi-Fi\(goes)"
        case .walk?: return "Paused during the walk\(goes)"
        case .house?: return sender.undecided.contains(row.url) ? "Choose a house" : "Waiting to upload\(to(row))"
        case .access?:
            if case .notAllowed(_, _, let page) = sender.account { return page == nil ? AccountRows.notIn : "Allow access to continue" }
            return "Sign in to continue"
        }
    }

    /// "Photo, Jan 1 at 5:47 PM" from "2030-01-01_174705-photo"; a name it cannot read is shown as it is.
    static func title(_ id: String) -> String { when(id).map { "\(id.contains("-walk") ? "Walk" : "Photo"), \($0)" } ?? id }

    private static func when(_ id: String) -> String? {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd_HHmmss"
        guard let d = f.date(from: String(id.prefix(17))) else { return nil }
        return d.formatted(.dateTime.month().day().hour().minute())
    }

    private static func thumbnail(_ url: URL) -> UIImage? {
        let options = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceThumbnailMaxPixelSize: 400] as CFDictionary
        return CGImageSourceCreateWithURL(url as CFURL, nil).flatMap { CGImageSourceCreateThumbnailAtIndex($0, 0, options) }.map { UIImage(cgImage: $0) }
    }

    private func load() {
        if sender.ids != Engine.sessions().map(\.lastPathComponent) { sender.refresh() }
        let urls = Engine.sessions()
        DispatchQueue.global(qos: .userInitiated).async {
            let found = urls.map { url -> Row in
                let files = (try? Finalizer.files(in: url)) ?? []
                let info = (try? Data(contentsOf: url.appendingPathComponent("session.json"))).flatMap { try? JSONDecoder().decode(SessionInfo.self, from: $0) }
                let preview = KeyFrame.make(url)
                return Row(id: url.lastPathComponent, url: url, stills: files.count { Photo.isPhoto($0.name) }, bytes: files.reduce(0) { $0 + $1.bytes },
                           cut: info?.ended_cleanly == false, preview: preview, thumb: preview.flatMap(Self.thumbnail), words: PhotoWords.read(url, info))
            }
            DispatchQueue.main.async { let now = Set(Engine.sessions().map(\.lastPathComponent)); rows = found.filter { now.contains($0.id) } }      // one may have been deleted meanwhile
        }
    }

    private func export(_ row: Row) {
        exporting = row.id
        progress = 0
        DispatchQueue.global(qos: .userInitiated).async {
            let done = Result { () throws -> [URL] in
                try? FileManager.default.removeItem(at: Self.exports)      // leftovers of an interrupted export
                try Finalizer.run(row.url)
                var last = 0.0
                let zip = try Zip.export(row.url, into: Self.exports) { p in
                    guard p - last > 0.02 || p == 1 else { return }
                    last = p
                    DispatchQueue.main.async { progress = p }
                }
                do { try Zip.check(zip, of: row.url) } catch is Zip.Broken { throw SendError.refused("The exported file was damaged. The capture on this iPhone is fine. Try again.") }
                // The picture goes along under the same name, so the two sit together wherever they land.
                guard let preview = KeyFrame.make(row.url) else { return [zip] }
                let picture = zip.deletingPathExtension().appendingPathExtension("jpg")
                try FileManager.default.copyItem(at: preview, to: picture)
                return [picture, zip]
            }
            DispatchQueue.main.async {
                exporting = nil
                switch done {
                case .success(let urls): shared = Shared(urls: urls)
                case .failure(let e):
                    try? FileManager.default.removeItem(at: Self.exports)
                    problem = (e as? SendError)?.text ?? e.localizedDescription
                }
            }
        }
    }
}

/// Says what was deleted, with a way back. It goes away by itself and needs no answer.
private struct DeletedBar: View {
    @EnvironmentObject var sender: Sender
    let bar: Sender.Bar

    private var action: String? { switch bar.kind { case .deleted: "Undo"; case .kept: "Delete anyway"; case .failed: nil } }

    var body: some View {
        HStack(spacing: 12) {
            Text(bar.text).font(.footnote)
            if let action { Button(action) { bar.kind == .deleted ? sender.undo() : sender.deleteAnyway() }.font(.footnote.bold()).foregroundStyle(.orange).frame(minHeight: 44).contentShape(.rect) }
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility2)
        .padding(.horizontal, 16).frame(minHeight: 44).background(Color(white: 0.22), in: .rect(cornerRadius: 22)).padding(.horizontal, 12)
        .accessibilityElement(children: .contain)
        .onChange(of: bar.id, initial: true) { AccessibilityNotification.Announcement(bar.text + (action.map { ". \($0) is at the bottom of the screen." } ?? "")).post() }
    }
}

/// AirDrop, Save to Files and the rest.
private struct ShareSheet: UIViewControllerRepresentable {
    let urls: [URL]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: urls, applicationActivities: nil) }
    func updateUIViewController(_ c: UIActivityViewController, context: Context) {}
}

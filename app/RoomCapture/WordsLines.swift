import SwiftUI

/// In the list, under a single photo: what was said, and the note, which can be changed until the photo is uploaded.
struct WordsLines: View {
    let words: PhotoWords, dir: URL, name: String
    let mayChange: () -> Bool, changed: () -> Void
    @State private var open = false

    var body: some View {
        if !words.said.isEmpty { Text("\u{201C}\(words.said)\u{201D}").font(.caption).lineLimit(2).accessibilityLabel("You said: \(words.said)") }
        if mayChange() {
            Button { open = true } label: {
                Text("\(words.note.isEmpty ? "Add note" : words.note) \(Text(Image(systemName: "pencil")).foregroundStyle(.secondary))")
                    .font(.caption).lineLimit(3).multilineTextAlignment(.leading).frame(minHeight: 32, alignment: .leading)
            }
            .buttonStyle(.borderless).foregroundStyle(words.note.isEmpty ? Color.orange : .primary)
            .accessibilityLabel(words.note.isEmpty ? "Add note, \(name)" : "Note: \(words.note)").accessibilityHint(words.note.isEmpty ? "" : "Changes the note")
            .sheet(isPresented: $open) { NotePage(words: words, dir: dir, mayChange: mayChange, changed: changed) }
        } else if !words.note.isEmpty { Text(words.note).font(.caption).lineLimit(3).accessibilityLabel("Note: \(words.note)") }
    }
}

private struct NotePage: View {
    let words: PhotoWords, dir: URL
    let mayChange: () -> Bool, changed: () -> Void
    @State private var typed = ""
    @State private var problem: String?
    @FocusState private var typing: Bool
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                if !words.said.isEmpty { Section("What you said") { Text(words.said) } }
                Section { TextField("Note", text: $typed, prompt: Text("What is it, and where?"), axis: .vertical).lineLimit(3...10).focused($typing) }
                if let problem { Text(problem).foregroundStyle(.yellow) }
            }
            .navigationTitle("Note").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Save", action: save) }
            }
        }
        .onAppear { typed = words.note; typing = true }
    }

    private func save() {
        guard mayChange() else { problem = "Couldn\u{2019}t save. The photo is being uploaded."; return }
        do { try PhotoWords.save(note: typed, in: dir); changed(); dismiss() } catch { problem = "Couldn\u{2019}t save: \(error.localizedDescription)" }
    }
}

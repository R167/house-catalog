// The issuer answers a sign-in by sending the browser to http://127.0.0.1:<port>/callback. This listens there, on this phone only,
// while the sign-in sheet is up. The code it gets works once, for a minute, and only with the verifier the app holds.
import Foundation
import Network

final class Loopback: @unchecked Sendable {
    enum Reply: Sendable { case code(Secret), cancelled }

    private let queue = DispatchQueue(label: "loopback")
    private var listener: NWListener?
    private var state = ""
    private var waiting: CheckedContinuation<Reply, Error>?
    private var early: Result<Reply, Error>?
    private(set) var port: UInt16 = 0

    /// Opens a free port.
    func open() async throws -> UInt16 {
        port = try await listen(on: .any)
        return port
    }

    /// iOS may close the port while the app is in the background, for instance when the person approves in another app.
    func reopen() async {
        let old = queue.sync { () -> NWListener? in let l = listener; listener = nil; return l }
        guard let old, let p = NWEndpoint.Port(rawValue: port) else { return }
        old.cancel()
        for _ in 0..<10 {
            if (try? await listen(on: p)) != nil { return }
            try? await Task.sleep(for: .milliseconds(200))
        }
    }

    /// Waits for the answer to the sign-in with this state.
    func reply(state: String) async throws -> Reply {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { c in
                queue.async {
                    self.state = state
                    if let e = self.early { c.resume(with: e) } else { self.waiting = c }
                }
            }
        } onCancel: { finish(.failure(CancellationError())) }
    }

    func close() {
        queue.async { self.listener?.cancel(); self.listener = nil }
        finish(.failure(CancellationError()))
    }

    private func finish(_ r: Result<Reply, Error>) {
        queue.async {
            guard self.early == nil else { return }     // the first answer counts
            self.early = r
            self.waiting?.resume(with: r)
            self.waiting = nil
        }
    }

    private func listen(on p: NWEndpoint.Port) async throws -> UInt16 {
        let params = NWParameters.tcp
        params.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: p)
        params.allowLocalEndpointReuse = true
        let l = try NWListener(using: params)
        l.newConnectionHandler = { [weak self] c in
            guard let self else { return c.cancel() }
            c.start(queue: self.queue)
            self.read(c, Data())
        }
        return try await withCheckedThrowingContinuation { done in
            // Called on the queue. Cleared once it has answered, so that it answers once.
            l.stateUpdateHandler = { s in
                switch s {
                case .ready: self.listener = l; done.resume(returning: l.port?.rawValue ?? 0)
                case .failed(let e): done.resume(throwing: e)
                case .waiting(let e): l.cancel(); done.resume(throwing: e)
                default: return
                }
                l.stateUpdateHandler = nil
            }
            l.start(queue: queue)
        }
    }

    private func read(_ c: NWConnection, _ had: Data) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 8192) { d, _, ended, error in
            let all = had + (d ?? Data())
            if let first = all.first, first != UInt8(ascii: "G") { return c.cancel() }      // not a GET; a try at https, say
            if let end = all.range(of: Data("\r\n".utf8)) { return self.answer(c, String(decoding: all[..<end.lowerBound], as: UTF8.self)) }
            if ended || error != nil || all.count > 8192 { return c.cancel() }
            self.read(c, all)
        }
    }

    private func answer(_ c: NWConnection, _ line: String) {
        let parts = line.split(separator: " ")
        guard parts.count == 3, parts[0] == "GET", let u = URLComponents(string: "http://127.0.0.1\(parts[1])"), u.path == "/callback" else { return say(c, "404 Not Found", "Page not found.") }
        func q(_ n: String) -> String { u.queryItems?.first { $0.name == n }?.value ?? "" }
        // Another page could guess the port, but not the state.
        guard !state.isEmpty, q("state") == state else { return say(c, "400 Bad Request", "This sign-in doesn\u{2019}t match. Sign in again from Room Capture.") }
        if !q("error").isEmpty { say(c, "200 OK", "Canceled. Return to Room Capture."); return finish(.success(.cancelled)) }
        guard IAPClient.looksLikeCode(q("code")) else { return say(c, "400 Bad Request", "No sign-in code received. Sign in again from Room Capture.") }
        say(c, "200 OK", "Approved. Return to Room Capture.")
        finish(.success(.code(Secret(q("code")))))
    }

    private func say(_ c: NWConnection, _ status: String, _ text: String) {
        let body = "<!doctype html><meta name=viewport content=width=device-width><meta name=color-scheme content='light dark'><p style='font:20px system-ui;margin:3em 1em'>\(text)"
        let head = "HTTP/1.1 \(status)\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: \(body.utf8.count)\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n\r\n"
        c.send(content: Data((head + body).utf8), completion: .contentProcessed { _ in c.cancel() })
    }
}

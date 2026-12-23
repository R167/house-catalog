// Signing in to the catalog's login system, by the protocol of github.com/R167/iap (iapclient): the person approves once on the
// issuer's page, the issuer gives a long-lived refresh credential, and that is traded for access tokens of an hour, each for one host.
//
// Rules this file keeps: the refresh credential is in the Keychain and goes only to the issuer; access tokens stay in memory and go
// only to the catalog over https; no redirect is followed; nothing here is logged or put in an error.
import CryptoKit
import Foundation
import Security

/// A value that does not print.
struct Secret: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable, Sendable {
    private let value: String
    init(_ v: String) { value = v }
    func reveal() -> String { value }
    var description: String { "<hidden>" }
    var debugDescription: String { "<hidden>" }
    var customMirror: Mirror { Mirror(self, children: []) }
}

struct IAPConfig: Sendable {
    /// The two addresses are settings of the build (Config/), which Info.plist hands on. The sign-in on a phone is tied to the issuer's
    /// exact address: with another one it counts as signed out.
    var issuer = Self.built("LoginAddress")
    var catalog = Self.built("CatalogAddress")
    /// These name the registration, agent:user:<email>:<machine>:<program>:*, so a grant can be written for it.
    var machine = "iphone", program = "room-capture"
    /// Always the same: the catalog ties a retry and the parts of an upload to the whole name.
    var session = "app"
    #if DEBUG
    /// Tests only: a certificate to trust for the local stand-ins.
    var testAnchor: Data?
    #endif

    /// The page where the person can let this phone in themselves, from a refusal that says that only their own choice is missing.
    /// Only one that is on the login page's own address over https is ever shown.
    func ownerPage(_ reason: String?, _ page: String?) -> URL? {
        guard reason == "owner_choice", let page, page.utf8.allSatisfy({ $0 > 0x20 && $0 < 0x7F }), let u = URL(string: page, encodingInvalidCharacters: false),
              u.scheme == "https", u.user == nil, u.password == nil, u.host == issuer.host, u.port == issuer.port else { return nil }
        return u
    }

    /// The tools on the Mac have no Info.plist; they say themselves where to go.
    private static func built(_ key: String) -> URL {
        (Bundle.main.object(forInfoDictionaryKey: key) as? String).flatMap(URL.init(string:)) ?? URL(string: "https://not-set.invalid")!
    }
}

enum IAPError: Error, Equatable {
    case signedOut                      // never signed in, or signed out here
    case ended                          // the registration was revoked or expired
    case notAllowed(principal: String, page: URL? = nil)    // signed in, but not let in to the catalog; `page`: where the person can change that themselves
    case unreachable(String)            // try again later
    case refused(String)                // the issuer said no, or something unexpected
    case keychain(OSStatus)
}

/// What is kept in the Keychain. `refresh` is empty once the issuer ended the registration: then only who it was is left.
struct Registration: Codable, Equatable {
    var issuer: String
    var principal: String               // agent:user:<email>:<machine>:<program>:*
    var expires: String?
    var refresh: String
    var email: String { principal.split(separator: ":", omittingEmptySubsequences: false).dropFirst(2).first.map(String.init) ?? principal }
}

extension Registration: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String { "Registration(\(principal))" }
    var debugDescription: String { description }
    var customMirror: Mirror { Mirror(self, children: ["principal": principal]) }
}

protocol CredentialStore: Sendable {
    func load() throws -> Registration?
    func save(_ r: Registration) throws
    func delete() throws
    /// Asked before anyone approves anything: a store that fails afterwards would lose the credential.
    func check() throws
}

/// One Keychain item: on this device only, never synced or backed up elsewhere, readable while the phone is unlocked.
struct KeychainStore: CredentialStore {
    var service = "\(Bundle.main.bundleIdentifier ?? "roomcapture").iap"
    var account = "registration"

    private var item: [CFString: Any] {
        [kSecClass: kSecClassGenericPassword, kSecAttrService: service, kSecAttrAccount: account,
         kSecAttrSynchronizable: false, kSecUseDataProtectionKeychain: true]
    }

    func load() throws -> Registration? {
        var q = item, out: CFTypeRef?
        q[kSecReturnData] = true
        let s = SecItemCopyMatching(q as CFDictionary, &out)
        if s == errSecItemNotFound { return nil }
        guard s == errSecSuccess, let d = out as? Data else { throw IAPError.keychain(s) }
        return try? JSONDecoder().decode(Registration.self, from: d)
    }

    func save(_ r: Registration) throws {
        let value: [CFString: Any] = [kSecValueData: try JSONEncoder().encode(r), kSecAttrAccessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
        var s = SecItemUpdate(item as CFDictionary, value as CFDictionary)
        if s == errSecItemNotFound { s = SecItemAdd(item.merging(value) { $1 } as CFDictionary, nil) }
        guard s == errSecSuccess else { throw IAPError.keychain(s) }
    }

    func delete() throws {
        let s = SecItemDelete(item as CFDictionary)
        guard s == errSecSuccess || s == errSecItemNotFound else { throw IAPError.keychain(s) }
    }

    func check() throws {
        let probe = KeychainStore(service: service, account: "check")
        try probe.save(Registration(issuer: "", principal: "", expires: nil, refresh: ""))
        try probe.delete()
    }
}

/// One sign-in, from opening the page to trading the code. The verifier never leaves the app except to the issuer's token address,
/// so whoever sees the code cannot use it.
struct LoginAttempt: Sendable {
    let url: URL
    let state: String
    /// XXXX-XXXX, also shown on the issuer's page when a code is copied by hand: tells two sign-ins apart, proves nothing.
    let check: String
    fileprivate let verifier: Secret
}

actor IAPClient {
    let config: IAPConfig
    private let store: CredentialStore
    private let http: URLSession
    private let now: @Sendable () -> Date
    private var token: (value: Secret, expires: Date)?
    private var minting: Task<Secret, Error>?
    private var epoch = 0               // goes up at every sign-in and sign-out, so that an older answer is not kept

    init(config: IAPConfig, store: CredentialStore, now: @escaping @Sendable () -> Date = { Date() }) {
        self.config = config
        self.store = store
        self.now = now
        http = HTTP.session(config, delegate: HTTP.Guard(config), timeout: CaptureSettings.Upload.signInSeconds)
    }

    /// Who is signed in; `refresh` is empty if the registration has ended.
    func registration() throws -> Registration? {
        guard let r = try store.load(), r.issuer == config.issuer.absoluteString else { return nil }
        return r
    }

    // MARK: signing in

    /// `port` is where the app listens on this phone for the issuer's answer; nil asks for a code to copy instead.
    nonisolated func startLogin(port: UInt16?) -> LoginAttempt {
        let verifier = Self.random(32), state = Self.random(16)
        let challenge = Self.base64url(Data(SHA256.hash(data: Data(verifier.utf8))))
        var c = URLComponents(url: config.issuer.appendingPathComponent("agents/authorize"), resolvingAgainstBaseURL: false)!
        c.queryItems = [.init(name: "machine", value: config.machine), .init(name: "program", value: config.program),
                        .init(name: "code_challenge", value: challenge), .init(name: "code_challenge_method", value: "S256")]
        if let port { c.queryItems! += [.init(name: "port", value: String(port)), .init(name: "state", value: state)] }
        else { c.queryItems! += [.init(name: "mode", value: "headless")] }
        return LoginAttempt(url: c.url!, state: state, check: Self.requestCheck(challenge), verifier: Secret(verifier))
    }

    /// Trades the code for the refresh credential and keeps that.
    @discardableResult
    func finishLogin(_ a: LoginAttempt, code: Secret) async throws -> Registration {
        guard Self.looksLikeCode(code.reveal()) else { throw IAPError.refused("This isn\u{2019}t a sign-in code.") }
        var answer: Answer?
        for wait in [1, 2, 4, 0] {      // a lost connection must not waste a code that is still good
            do { answer = try await ask(["grant_type": "authorization_code", "code": code.reveal(), "code_verifier": a.verifier.reveal()]); break }
            catch IAPError.unreachable(let why) {
                if wait == 0 { throw IAPError.unreachable(why) }
                try await Task.sleep(for: .seconds(wait))
            } catch IAPError.ended { throw IAPError.refused("The code was already used or has expired.") }
        }
        guard let answer, let refresh = answer.refresh_token, Self.usable(refresh, prefix: "iapr_"), let principal = answer.principal,
              principal.hasPrefix("agent:user:"), principal.hasSuffix(":\(config.machine):\(config.program):*") else {
            throw IAPError.refused("Unexpected response from the sign-in page.")
        }
        let r = Registration(issuer: config.issuer.absoluteString, principal: principal, expires: answer.expires_at, refresh: refresh)
        try store.save(r)
        token = nil
        epoch += 1
        return r
    }

    /// Forgets the credential on this phone. The registration itself stays until it is revoked at the issuer, or 30 days unused.
    func signOut() throws {
        try store.delete()
        token = nil
        epoch += 1
    }

    // MARK: tokens

    /// Puts the access token on a request, and only on one that goes to the catalog.
    func authorize(_ request: URLRequest) async throws -> URLRequest {
        var r = request
        r.setValue(nil, forHTTPHeaderField: "Proxy-Authorization")
        guard let u = r.url, u.scheme == "https", u.user == nil, u.host?.lowercased() == config.catalog.host, u.port == config.catalog.port else {
            throw IAPError.refused("This isn\u{2019}t the catalog\u{2019}s address.")
        }
        r.setValue("Bearer \(try await accessToken().reveal())", forHTTPHeaderField: "Proxy-Authorization")
        return r
    }

    /// The catalog refused the token: the next request gets a new one.
    func dropToken() { token = nil }

    private func accessToken() async throws -> Secret {
        if let t = token, t.expires > now().addingTimeInterval(60) { return t.value }
        // One at a time: two grants at once could present a credential that the other has just replaced.
        if let m = minting { return try await m.value }
        let m = Task { try await mint() }
        minting = m
        defer { minting = nil }
        return try await m.value
    }

    private func mint() async throws -> Secret {
        guard var r = try registration() else { throw IAPError.signedOut }
        guard !r.refresh.isEmpty else { throw IAPError.ended }
        let mine = epoch, asked = now()
        // The issuer may hand over a new refresh credential, with a token or with a refusal. It is saved before anything else;
        // if that fails the answer is not used, and the old credential stays good until the new one is first presented.
        func keep(_ a: Answer) throws {
            guard let next = a.refresh_token, mine == epoch else { return }
            guard Self.usable(next, prefix: "iapr_") else { throw IAPError.refused("Unexpected response from the sign-in page.") }
            r.refresh = next
            r.expires = a.registration_expires_at ?? r.expires
            try store.save(r)
        }
        do {
            let a = try await ask(["grant_type": "refresh_token", "refresh_token": r.refresh, "session": config.session,
                                   "audience": config.catalog.host!, "rotate": "1"], onRefusal: keep)
            try keep(a)
            guard mine == epoch else { throw IAPError.signedOut }
            guard let t = a.access_token, Self.usable(t, prefix: "") else { throw IAPError.refused("Unexpected response from the sign-in page.") }
            token = (Secret(t), asked.addingTimeInterval(Double(a.expires_in ?? 0)))
            return Secret(t)
        } catch IAPError.ended {
            if mine == epoch { r.refresh = ""; try store.save(r) }      // who it was stays, for "sign in again"
            throw IAPError.ended
        }
    }

    // MARK: the issuer's token address

    private struct Answer: Decodable {
        var refresh_token, access_token, principal, expires_at, registration_expires_at, error, reason, allow_url: String?
        var expires_in: Int?
    }

    private func ask(_ form: [String: String], onRefusal: ((Answer) throws -> Void)? = nil) async throws -> Answer {
        var req = URLRequest(url: config.issuer.appendingPathComponent("api/agent/token"))
        req.httpMethod = "POST"
        req.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        let plain = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        req.httpBody = Data(form.map { "\($0)=\($1.addingPercentEncoding(withAllowedCharacters: plain)!)" }.joined(separator: "&").utf8)
        let data: Data, status: Int
        do {
            let (d, resp) = try await http.data(for: req)
            (data, status) = (d, (resp as? HTTPURLResponse)?.statusCode ?? 0)
        } catch let e as URLError where e.code != .cancelled { throw IAPError.unreachable(HTTP.why(e)) }
        let a = try? JSONDecoder().decode(Answer.self, from: data)
        if status == 200, let a { return a }
        if a?.error == "invalid_grant" { throw IAPError.ended }
        if a?.error == "forbidden" {
            if let a { try onRefusal?(a) }
            throw IAPError.notAllowed(principal: a?.principal ?? "", page: config.ownerPage(a?.reason, a?.allow_url))
        }
        if status == 429 || status >= 500 { throw IAPError.unreachable("The sign-in page isn\u{2019}t responding (\(status)).") }
        throw IAPError.refused("The sign-in page refused the request (\(status)).")
    }

    // MARK: small parts

    static func looksLikeCode(_ s: String) -> Bool { s.wholeMatch(of: #/[A-Za-z0-9_-]{43}/#) != nil }

    static func requestCheck(_ challenge: String) -> String {
        let sum = Array(SHA256.hash(data: Data("iap login request\u{0}\(challenge)".utf8)).prefix(5))
        let bits = sum.reduce(UInt64(0)) { $0 << 8 | UInt64($1) }, letters = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
        let s = (0..<8).map { String(letters[Int(bits >> UInt64(35 - 5 * $0) & 31)]) }.joined()
        return "\(s.prefix(4))-\(s.suffix(4))"
    }

    private static func usable(_ s: String, prefix: String) -> Bool {
        s.hasPrefix(prefix) && s.count > prefix.count && s.utf8.allSatisfy { $0 > 0x20 && $0 < 0x7F }
    }

    static func base64url(_ d: Data) -> String {
        d.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }

    private static func random(_ n: Int) -> String {
        var g = SystemRandomNumberGenerator()       // the system's secure source
        return base64url(Data((0..<n).map { _ in UInt8.random(in: 0...255, using: &g) }))
    }
}

enum HTTP {
    /// Nothing on disk, no cookies, and no proxy: URLSession would hand a Proxy-Authorization header to a Wi-Fi network's proxy, in the clear.
    static func session(_ config: IAPConfig, delegate: Guard, timeout: TimeInterval) -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.connectionProxyDictionary = [:]
        c.urlCache = nil
        c.httpCookieStorage = nil
        c.urlCredentialStorage = nil
        c.timeoutIntervalForRequest = timeout
        return URLSession(configuration: c, delegate: delegate, delegateQueue: nil)
    }

    /// Follows no redirect: the catalog and the issuer send none to a program, and a token must not travel on one.
    final class Guard: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
        #if DEBUG
        private let anchor: SecCertificate?
        init(_ config: IAPConfig) { anchor = config.testAnchor.flatMap { SecCertificateCreateWithData(nil, $0 as CFData) } }
        #else
        init(_ config: IAPConfig) {}
        #endif

        func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest,
                        completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }

        #if DEBUG
        func urlSession(_ s: URLSession, didReceive c: URLAuthenticationChallenge, completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            guard let anchor, let trust = c.protectionSpace.serverTrust else { return completionHandler(.performDefaultHandling, nil) }
            SecTrustSetAnchorCertificates(trust, [anchor] as CFArray)
            completionHandler(SecTrustEvaluateWithError(trust, nil) ? .useCredential : .cancelAuthenticationChallenge, URLCredential(trust: trust))
        }
        #endif
    }

    static func why(_ e: URLError) -> String {
        switch e.code {
        case .notConnectedToInternet, .dataNotAllowed, .internationalRoamingOff: "No internet connection."
        case .timedOut: "The connection timed out."
        case .cannotFindHost, .dnsLookupFailed, .cannotConnectToHost: "Couldn\u{2019}t reach the server."
        case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateNotYetValid, .serverCertificateHasUnknownRoot:
            "The connection wasn\u{2019}t secure, so nothing was uploaded."
        default: "The connection was lost."
        }
    }
}

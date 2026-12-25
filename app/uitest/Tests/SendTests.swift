// Drives the app in the simulator against fakes/, as a person would: fakes.sh runs it. Each test goes through a whole path, because what a
// screen test is for is that the buttons, pages and questions of iOS are joined up. What the app decides is tested without a screen, in
// sendtest/ and coretest/, a hundred times as fast: put a new case there. Screenshots are kept in the result bundle.
import XCTest

/// XCTest's own waitForExistence looks for the first time after a whole second, which was half the time of these tests.
extension XCUIElement {
    func shows(_ seconds: Double) -> Bool { wait(seconds) { exists } }
    /// Right after the map has closed, the buttons under it are there but take no tap.
    func takesTaps(_ seconds: Double) -> Bool { wait(seconds) { exists && isHittable } }
    func goes(_ seconds: Double) -> Bool { wait(seconds) { !exists } }
    private func wait(_ seconds: Double, _ yes: () -> Bool) -> Bool {
        let end = Date().addingTimeInterval(seconds)
        while !yes() { if Date() > end { return false }; RunLoop.current.run(until: Date().addingTimeInterval(0.05)) }
        return true
    }
}

final class SendTests: XCTestCase {
    static let env = ProcessInfo.processInfo.environment
    let app = XCUIApplication(bundleIdentifier: env["APP_BUNDLE_ID"] ?? "com.example.roomcapture.dev")
    let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")

    @discardableResult func control(_ q: String = "") -> String {
        let done = expectation(description: q)
        var said = ""
        URLSession.shared.dataTask(with: URL(string: "http://127.0.0.1:\(Self.env["CONTROL"] ?? "")/\(q.isEmpty ? "" : "set?" + q)")!) { d, _, e in XCTAssertNil(e); said = String(decoding: d ?? Data(), as: UTF8.self); done.fulfill() }.resume()
        wait(for: [done], timeout: 30)
        return said
    }
    func shot(_ name: String) { let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a) }
    /// What the screen and the stand-ins had, for a failure.
    func fail(_ why: String, _ line: UInt) { shot("missing"); XCTFail(why + " stand-ins: " + control() + "\n" + app.debugDescription, line: line) }
    func text(_ text: String) -> XCUIElement { app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch }
    func see(_ t: String, _ seconds: Double = 30, line: UInt = #line) { if !text(t).shows(seconds) { fail("no \u{201C}\(t)\u{201D}", line) } }
    func gone(_ t: String, _ seconds: Double = 30, line: UInt = #line) { if !text(t).goes(seconds) { fail("still \u{201C}\(t)\u{201D}", line) } }
    func button(_ label: String, line: UInt = #line) -> XCUIElement {
        let b = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", label)).firstMatch
        if !b.shows(30) { fail("no button \u{201C}\(label)\u{201D}", line) }
        return b
    }
    /// By its picture, which keeps the date in its label when the capture has a name.
    func row(_ title: String) -> XCUIElement { app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "View " + title)).firstMatch }
    func delete(_ title: String, line: UInt = #line) {
        if !row(title).shows(30) { fail("no row \(title)", line) }
        row(title).swipeLeft(); app.buttons["Delete"].firstMatch.tap()
    }

    /// As after an installation, with three captures; `fresh: false` goes on with what is there. See Staged in the app.
    func start(_ show: String = "list", fresh: Bool = true, _ more: [String: String] = ["MAY": "1"]) {
        if fresh { control("reset=1") }
        app.launchEnvironment = ["FAKES": Self.env["PORT"] ?? "", "SHOW": show].merging(fresh ? ["FRESH": Self.env["CAPTURE"] ?? ""] : [:]) { $1 }.merging(more) { $1 }
        // launch() would end a running one too, but on a busy Mac it then sometimes looks for that one's process, which is gone, and fails.
        if app.state != .notRunning { app.terminate() }
        app.launch()
    }
    let largest = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]

    /// The system asks first, then shows the page. On a busy Mac the question may take long to come, so it is answered whenever it does.
    func openPage(_ until: XCUIElement, line: UInt = #line) {
        let go = springboard.buttons["Continue"], end = Date().addingTimeInterval(60)
        while !until.exists {
            if Date() > end { return fail("no page", line) }
            if go.exists { go.tap(); _ = go.goes(30) } else { _ = until.shows(0.2) }
        }
    }
    func register(line: UInt = #line) { let b = app.webViews.buttons["Register"]; openPage(b, line: line); b.tap() }

    /// Holds the photo button until that shows. A busy Mac may take a hold for a tap, so then it is held longer.
    func hold(_ until: XCUIElement, line: UInt = #line) {
        for s in [1.0, 5, 20] { button("Take photo", line: line).press(forDuration: s); if until.shows(30) { return } }
        fail("no hold", line)
    }
    /// A list only has the rows that are near the screen.
    func scroll(_ t: String, line: UInt = #line) { for _ in 0..<8 where !text(t).exists { app.swipeUp() }; see(t, line: line) }

    override func setUp() { continueAfterFailure = false }

    /// The whole way of a capture: signing in, sending, a catalog that is down, a second house, a walk in between, one that arrived damaged,
    /// deleting what was sent, a restart, and signing out.
    func testSend() {
        start()
        see("Not signed in"); see("3 not uploaded."); see("tap Register to connect this app"); shot("01-signed-out")
        control("speed=20000")                      // slow enough that it is still on its way when the page has closed
        button("Upload Walk").tap(); register()
        see("Uploading 1 of 1", 30); see("Uploading to Example House, ")
        shot("02-uploading")
        control("speed=0"); see("Uploaded to Example House, CP-1", 30); see("2 not uploaded"); see("Upload to, Example House"); shot("03-two-left")

        control("sites=2"); button("Done").tap(); button("Captures, 2 not uploaded").tap(); see("Upload to, Choose a house")
        control("down=1")
        button("Upload all 2").tap()
        see("The catalog isn\u{2019}t responding (503). Retrying while the app is open."); see("Waiting for the catalog"); shot("04-waiting")
        button("Done").tap(); see("Waiting for the catalog. 2 not uploaded"); shot("05-camera-waiting")
        button("Start walk").tap(); see("Upload paused during the walk"); shot("06-a-walk-first")
        button("Stop").tap(); gone("Upload paused during the walk")
        control("down=0")
        button("Captures, 2 not uploaded").tap()
        see("To skip this question, set a default house in Settings.", 30); shot("07-which-house"); button("Example Cabin").tap()
        see("All 3 uploaded", 30); see("Uploaded to Example Cabin, CP-3"); shot("08-all-sent")

        control("unread=CP-1&part=CP-2")
        button("All 3 uploaded").tap()
        see("a complete, readable copy of 1 capture"); see("2 uploaded captures will stay"); app.swipeUp(); shot("09-delete-the-sent")
        button("Delete uploaded captures").tap(); see("Photo deleted"); shot("10-deleted")
        button("Undo").tap(); gone("Photo deleted")
        app.navigationBars.buttons.firstMatch.tap()
        see("The uploaded file is damaged. Keep this copy and upload it again."); see("The catalog can\u{2019}t read all of it. Keep this copy."); shot("11-damaged")
        delete("Walk"); see("Not deleted. The catalog can\u{2019}t read this walk."); XCTAssertTrue(button("Delete anyway").exists && row("Walk").exists); shot("12-not-deleted")
        button("Upload again, Walk").tap(); see("CP-4", 30); see("All 3 uploaded")

        control("move=CP-4&sites=1")                            // to the cabin, which is not shared any more
        app.terminate(); start(fresh: false)                    // the Keychain and what is known to be sent
        see("Moved to a house that isn\u{2019}t shared with you."); shot("14-moved-out-of-sight")
        control("sites=2"); button("Done").tap(); button("Captures").tap(); see("Uploaded to Example Cabin, CP-4"); shot("15-moved")
        button("All 3 uploaded").tap(); see("you@example.com"); app.swipeUp()
        button("Sign out").tap(); see("Sign out?"); shot("13-sign-out")
        app.buttons.matching(identifier: "Sign out").allElementsBoundByIndex.last!.tap()
        see("Not signed in"); see("CP-4")
    }

    /// Two houses: the default is set in Settings, the upload screen shows it and takes another one for once. Then no Wi-Fi, a default that is gone.
    func testHouses() {
        start(); control("sites=2")
        button("Sign in").tap(); register(); see("you@example.com", 30)
        see("Upload to, Choose a house"); shot("70-no-default")
        button("3 not uploaded").tap(); button("Default house").tap()
        see("Uploads"); button("Default house").tap(); button("Example House").tap()
        see("You can choose another house when you upload."); shot("71-settings")
        app.navigationBars.buttons.firstMatch.tap(); app.navigationBars.buttons.firstMatch.tap()
        see("Upload to, Example House"); shot("72-default")
        button("Upload to").tap(); shot("73-choice"); button("Example Cabin").tap()
        see("Upload to, Example Cabin, For these uploads only. Default: Example House"); shot("74-other-house")
        control("speed=20000"); button("Upload Walk").tap(); see("Uploading to Example Cabin"); shot("75-uploading")
        control("speed=0"); see("Uploaded to Example Cabin, CP-1", 30)

        app.terminate(); start(fresh: false, ["MAY": "1", "CELLULAR": "1"])
        see("Upload to, Example House")
        button("2 not uploaded").tap(); button("Default house").tap()
        let only = app.switches["Upload on Wi-Fi only"]
        XCTAssertTrue(only.shows(30)); only.switches.firstMatch.tap()
        app.navigationBars.buttons.firstMatch.tap(); app.navigationBars.buttons.firstMatch.tap()
        button("Upload all 2").tap(); see("Waiting for Wi-Fi. Keep the app open"); see("Waiting for Wi-Fi. Goes to Example House."); shot("76-waiting-for-wifi")
        button("Stop").tap()
        control("sites=3"); button("Done").tap(); button("Captures").tap()
        see("Example House is no longer shared with you."); shot("77-default-gone")
    }

    /// Delete asks nothing and can be undone; a walk has a name, and it can be changed. Then the page of the login cannot answer by itself: a
    /// code to copy. And nobody gave this phone a grant.
    func testDeleteThenCode() {
        start(); control("allow=0")
        button("Walk, ").tap()
        let name = app.alerts.textFields.firstMatch
        XCTAssertTrue(name.shows(30)); name.tap(); name.typeText(" and lamp"); app.alerts.buttons["Save"].tap()
        see("and lamp"); delete("Walk"); see("Walk deleted"); see("2 not uploaded."); XCTAssertEqual(app.alerts.count + app.sheets.count, 0); XCTAssertFalse(row("Walk").exists); shot("30-walk-deleted")
        button("Undo").tap(); see("3 not uploaded."); see("and lamp"); XCTAssertFalse(app.buttons["Undo"].exists)
        see("You said: "); button("Add note").tap(); see("What you said")
        let note = app.descendants(matching: .any).matching(NSPredicate(format: "placeholderValue == 'What is it, and where?'")).firstMatch
        XCTAssertTrue(note.shows(30)); note.tap(); note.typeText("Outlet left of the kitchen sink. It is dead."); shot("31-note"); button("Save").tap()
        see("Note: Outlet left of the kitchen sink"); shot("32-note-in-the-list")

        button("Sign in").tap()
        let done = app.buttons.matching(NSPredicate(format: "label IN {'Cancel','Close'}")).firstMatch
        openPage(done); done.tap()
        see("Sign-in wasn\u{2019}t finished"); shot("20-closed")
        button("Sign in with a code").tap(); button("Open sign-in page").tap(); register()
        see("Paste this code")                                  // not photographed: the code is on it
        let code = app.webViews.staticTexts.matching(NSPredicate(format: "label MATCHES '[A-Za-z0-9_-]{43}'")).firstMatch
        XCTAssertTrue(code.shows(30)); let typed = code.label
        app.buttons["Close"].firstMatch.tap()
        let field = app.secureTextFields.firstMatch
        XCTAssertTrue(field.shows(30)); field.tap(); field.typeText(typed); shot("21-code-typed")
        app.collectionViews.buttons.matching(NSPredicate(format: "label == 'Sign in'")).allElementsBoundByIndex.last!.tap()
        see("Ask the house owner for access."); shot("22-not-in")
        button("3 not uploaded").tap(); button("Check again").tap(); see("Access not granted yet")
        button("Details").tap(); see("agent:user:you@example.com:iphone:room-capture:*"); shot("23-ask-the-owner")
        control("allow=2"); button("Check again").tap(); see("isn\u{2019}t allowed to use the catalog yet"); shot("24-allow-it-yourself")
        app.navigationBars.buttons.firstMatch.tap(); see("3 not uploaded"); shot("25-allow-in-the-list")
        app.descendants(matching: .any).matching(NSPredicate(format: "label == 'Allow access'")).firstMatch.tap()
        XCTAssertTrue(XCUIApplication(bundleIdentifier: "com.apple.mobilesafari").wait(for: .runningForeground, timeout: 30))
        control("allow=1"); app.activate(); gone("Allow access")
    }

    /// The welcome and the camera screen at the largest text. All of the first can be read, with Continue in reach. During a walk Help gives a hint over the running camera, where it covers nothing, and the list
    /// stays shut; otherwise both open, and the camera pauses meanwhile.
    func testWalk() {
        app.launchArguments = largest
        welcome("56-welcome-large", ["ASK": "1"])
        let last = text("Captures stay on this iPhone"), go = button("Continue")
        for _ in 0..<8 where last.frame.maxY > go.frame.minY { app.swipeUp(velocity: .fast) }
        XCTAssertLessThanOrEqual(last.frame.maxY, go.frame.minY); XCTAssertTrue(go.isHittable); shot("57-welcome-large-end"); go.tap()
        see("Take photo"); shot("40-camera-large")
        // The camera's picture is all of the photo, 3 to 4, and stays as it is when a walk starts.
        let camera = app.descendants(matching: .any)["camera"].firstMatch
        XCTAssertTrue(camera.shows(30))
        let picture = camera.frame
        XCTAssertEqual(picture.height / picture.width, 4.0 / 3, accuracy: 0.01, "\(picture)")
        button("Start walk").tap()
        XCTAssertTrue(app.buttons["Capture"].shows(30)); shot("41-walk-large")       // not \u{201C}Captures\u{201D}
        XCTAssertEqual(camera.frame, picture)
        let folder = button("Captures"), hint = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'ignore that one'")).firstMatch
        XCTAssertFalse(folder.isEnabled); folder.coordinate(withNormalizedOffset: .init(dx: 0.5, dy: 0.5)).tap()
        button("Help").tap()
        XCTAssertTrue(hint.shows(30)); shot("42-walk-hint-large")
        let stop = button("Stop"), here = app.buttons["Capture"], aim = app.coordinate(withNormalizedOffset: .zero).withOffset(.init(dx: picture.midX, dy: picture.midY))
        XCTAssertTrue(stop.isHittable && here.isHittable)
        XCTAssertGreaterThanOrEqual(here.frame.height, 60); XCTAssertGreaterThan(here.frame.minY - stop.frame.maxY, 200)
        XCTAssertFalse(hint.frame.intersects(stop.frame) || hint.frame.intersects(here.frame))
        XCTAssertFalse(hint.frame.insetBy(dx: -30, dy: -30).contains(aim.screenPoint), "\(hint.frame) \(aim.screenPoint)")
        button("Hide help").tap(); XCTAssertTrue(hint.goes(30))
        see("camera: on"); XCTAssertFalse(text("camera: on off").exists)       // neither paused it
        stop.tap(); see("Take photo")
        button("Help").tap(); see("Aim and tap Capture"); shot("43-help-large")
        button("Settings").tap(); see("Default house"); shot("45-settings-top-large"); scroll("Photo size"); shot("45-settings-large"); app.navigationBars.buttons.firstMatch.tap(); see("Aim and tap Capture")
        see("camera: on off"); button("Done").tap(); see("camera: on off on")
        button("Captures").tap(); see("Not signed in"); shot("44-list-large"); button("Done").tap()
        see("camera: on off on off on")
        // Holding has sound, until the finger goes. That a tap has none is a matter of 0.3 s, and tested in coretest/.
        button("Take photo").tap(); see("off on photo"); see("Take photo")
        hold(text("photo sound quiet")); see("Take photo")
        // Left and opened again.
        XCUIDevice.shared.press(.home); XCTAssertTrue(app.wait(for: .runningBackground, timeout: 30) || app.state != .runningForeground); app.activate()
        see("sound quiet off on"); see("Take photo")
        start("talk", ["MAY": "1"]); see("Let go when"); shot("45-held-large")
        app.launchArguments = []; start("talk", ["MAY": "1"]); see("Let go when"); shot("46-held")
        start("idle", ["MAY": "1"]); see("Take photo"); shot("47-photo-button")
    }

    /// Stop stops at once. With the map turned on in Settings it shows that first, and the walk goes on until Done, or until the app is left.
    func testMap() {
        let title = "Did you get everything here?"
        start("walk", ["HOUSE": "1", "MAY": "1"])
        see("Recording"); button("Stop").tap(); see("Take photo"); XCTAssertFalse(text(title).exists)
        button("Help").tap(); button("Settings").tap()
        let map = app.switches["Show a map after each walk"]; XCTAssertTrue(map.shows(30) && map.value as? String == "0"); shot("60-settings")
        map.switches.firstMatch.tap(); XCTAssertEqual(map.value as? String, "1")
        let close = app.switches["Show a close-up after each photo"]; XCTAssertTrue(close.shows(30) && close.value as? String == "0")
        close.switches.firstMatch.tap(); XCTAssertEqual(close.value as? String, "1"); shot("64-settings-close-up")
        app.navigationBars["Settings"].buttons.firstMatch.tap(); button("Done").tap()
        button("Start walk").tap(); see("Recording"); XCTAssertTrue(app.buttons["Capture"].shows(30))
        let photo = app.images["Close-up of the photo"]; XCTAssertFalse(photo.exists)
        app.buttons["Capture"].tap(); XCTAssertTrue(photo.shows(30)); see("5 captured"); shot("65-close-up")
        XCTAssertLessThan(photo.frame.maxY, app.buttons["Capture"].frame.minY); XCTAssertGreaterThan(photo.frame.minY, app.buttons["Capture"].frame.minY / 2 + 22)       // the crosshair stays free
        app.buttons["Capture"].tap(); see("6 captured"); XCTAssertTrue(photo.shows(30))      // the next tap does not wait for it
        button("Stop").tap(); see(title); XCTAssertFalse(photo.exists)
        XCTAssertTrue(text("Recording").exists && !app.buttons["Stop"].exists && !app.buttons["Capture"].isHittable)
        XCTAssertTrue(app.otherElements["Map of this walk"].exists || app.images["Map of this walk"].exists || text("Map of this walk").exists); shot("61-map")
        button("Keep going").tap(); gone(title); XCTAssertTrue(app.buttons["Capture"].takesTaps(30)); shot("62-dots")
        button("Stop").tap(); see(title); see("Still recording")
        button("Done").tap()
        see("Take photo"); gone(title); XCTAssertTrue(button("Start walk").takesTaps(30)); XCTAssertFalse(app.buttons["Stop"].exists)
        button("Start walk").tap(); see("Recording"); button("Stop").tap(); see(title)
        XCUIDevice.shared.press(.home); XCTAssertTrue(app.wait(for: .runningBackground, timeout: 30) || app.state == .runningBackgroundSuspended); app.activate()
        see("Take photo"); gone(title); XCTAssertFalse(app.buttons["Stop"].exists)
        // Done is tapped twice: the second one falls on Start walk, and does nothing.
        app.launchArguments = ["-mapAfterWalk", "<true/>"]; start("walk", ["HOUSE": "1", "MAY": "1", "REST": "1"])
        button("Stop").tap(); see(title)
        let done = button("Done").frame, left = app.coordinate(withNormalizedOffset: .zero).withOffset(.init(dx: done.minX + 20, dy: done.midY))
        left.tap(); gone(title); left.tap(); see("Take photo"); XCTAssertFalse(app.buttons["Stop"].exists)
    }

    /// The system's question for `what`, which has to be the only one there is.
    func answer(_ what: String, _ allow: Bool, line: UInt = #line) {
        let a = springboard.alerts.matching(NSPredicate(format: "label CONTAINS[c] %@", what)).firstMatch
        if !a.shows(30) { fail("no question for the \(what)", line) }
        a.buttons[allow ? "Allow" : "Don\u{2019}t Allow"].firstMatch.tap()
        XCTAssertTrue(a.goes(30), line: line)
    }
    func welcome(_ name: String, _ more: [String: String] = [:]) {
        start("idle", ["CAMERA": "1"].merging(more) { $1 })
        see("Welcome to Room Capture"); XCTAssertTrue(button("Continue").isHittable); shot(name)
        XCTAssertFalse(springboard.alerts.firstMatch.exists)            // nothing is asked before Continue
        XCTAssertFalse(text("camera:").exists)                          // nor does the camera run
    }
    /// iOS ends an app that is running when its permission changes, and XCTest then waits up to half a minute for it: so it is ended first.
    func forget() { app.terminate(); app.resetAuthorizationStatus(for: .camera); app.resetAuthorizationStatus(for: .microphone) }

    /// First the welcome screen, then the camera, then the microphone. Walks go without sound.
    func testFirstLaunch() {
        forget(); welcome("50-welcome")
        button("Continue").tap()
        answer("camera", true); answer("microphone", false)
        see("Take photo"); see("camera: on"); XCTAssertFalse(app.buttons["Continue"].exists)
        // Held: the photo is taken, and it says once why there is no sound.
        let a = app.alerts["Microphone access is off"]
        hold(a); see("photo"); shot("58-photo-without-sound"); a.buttons["OK"].tap(); XCTAssertTrue(a.goes(30))
        button("Take photo").press(forDuration: 1); see("photo photo"); see("Take photo"); XCTAssertFalse(a.exists)
        button("Start walk").tap()
        XCTAssertTrue(a.shows(30) && a.buttons["Open Settings"].exists && a.buttons["Cancel"].exists); shot("51-no-microphone"); a.buttons["Start walk"].tap()
        see("Microphone off. No audio is recorded."); shot("52-walk-without-sound")
        button("Stop").tap(); button("Start walk").tap(); see("Microphone off."); XCTAssertFalse(a.exists)       // said once
        button("Stop").tap(); button("Help").tap(); button("Settings").tap(); see("Uploads"); shot("48-settings-top"); scroll("About 34 MB per minute"); scroll("Units"); shot("49-settings-end"); app.navigationBars.buttons.firstMatch.tap()
        see("Aim and tap Capture"); app.swipeUp(velocity: .fast); app.swipeUp(velocity: .fast); button("Welcome screen").tap()
        see("Welcome to Room Capture"); XCTAssertFalse(app.buttons["Continue"].exists || springboard.alerts.firstMatch.exists); shot("53-welcome-from-help")
    }

    /// Without the camera nothing starts, and the way to Settings is there.
    func testNoCamera() {
        forget(); welcome("54-welcome")
        button("Continue").tap(); answer("camera", false); answer("microphone", true)
        see("Camera access is off"); XCTAssertTrue(button("Open Settings").isHittable)
        XCTAssertFalse(button("Take photo").isEnabled || button("Start walk").isEnabled); XCTAssertFalse(text("camera: on").exists); shot("55-no-camera")
        button("Captures").tap(); see("Not signed in")
    }

    /// The answer to the phone's own port has to arrive every time. Only by hand, after a change to signing in: ./fakes.sh test testManyTimes
    func testManyTimes() {
        start()
        for n in 1...12 {
            if n % 2 == 0 { app.terminate(); start(fresh: false) }
            button("Sign in").tap(); register()
            let t = Date()
            see("you@example.com")
            print("sign-in \(n): \(String(format: "%.1f", Date().timeIntervalSince(t))) s after Register")
            button("3 not uploaded").tap(); app.swipeUp(); button("Sign out").tap(); see("Sign out?")
            app.buttons.matching(identifier: "Sign out").allElementsBoundByIndex.last!.tap(); see("Not signed in")
        }
    }
}

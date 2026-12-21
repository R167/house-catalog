// Drives the app in the simulator against fakes/, as a person would: uitest.sh runs it. Screenshots are kept in the result bundle.
import XCTest

final class SendTests: XCTestCase {
    let app = XCUIApplication(bundleIdentifier: ProcessInfo.processInfo.environment["APP_BUNDLE_ID"] ?? "com.example.roomcapture")
    let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")

    func control(_ q: String) {
        let done = expectation(description: q)
        URLSession.shared.dataTask(with: URL(string: "http://127.0.0.1:18480/set?\(q)")!) { _, _, e in XCTAssertNil(e); done.fulfill() }.resume()
        wait(for: [done], timeout: 10)
    }
    func shot(_ name: String) {
        Thread.sleep(forTimeInterval: 0.8)
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    func see(_ text: String, _ seconds: Double = 15, line: UInt = #line) {
        let m = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch
        if !m.waitForExistence(timeout: seconds) { shot("missing"); XCTFail("no “\(text)” " + seen() + app.debugDescription, line: line) }
    }
    func button(_ label: String, line: UInt = #line) -> XCUIElement {
        let b = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", label)).firstMatch
        if !b.waitForExistence(timeout: 15) { shot("missing"); XCTFail("no button “\(label)” " + seen() + app.debugDescription, line: line) }
        return b
    }
    /// What the stand-ins saw, for a failure.
    func seen() -> String {
        var log = ""; let done = expectation(description: "log")
        URLSession.shared.dataTask(with: URL(string: "http://127.0.0.1:18480/")!) { d, _, _ in log = String(decoding: d ?? Data(), as: UTF8.self); done.fulfill() }.resume()
        wait(for: [done], timeout: 10)
        return "stand-ins: " + log + "\n"
    }
    func start(_ more: [String: String] = [:]) {
        app.launchEnvironment = ["FAKES": "1", "SHOW": "list"].merging(more) { $1 }
        app.launch()
    }
    func gone(_ text: String, _ seconds: Double = 30, line: UInt = #line) {
        let m = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch
        if !m.waitForNonExistence(timeout: seconds) { shot("missing"); XCTFail("still “\(text)” " + seen(), line: line) }
    }
    /// The system asks once whether the app may send a notification. Its answer to the app can take half a minute after an installation.
    func notifications(_ allow: Bool, must: Bool = false, keep name: String? = nil) {
        let b = springboard.alerts.buttons[allow ? "Allow" : "Don\u{2019}t Allow"]
        if b.waitForExistence(timeout: must ? 60 : 5) { if let name { shot(name) }; b.tap() } else if must { shot("missing"); XCTFail("it did not ask") }
    }
    /// The system asks first, then shows the page.
    func openPage() {
        let go = springboard.buttons["Continue"]
        if go.waitForExistence(timeout: 10) { go.tap() }
    }

    func signOut(keep name: String? = nil) {
        app.swipeUp()
        button("Sign out").tap()
        Thread.sleep(forTimeInterval: 1); if let name { shot(name) }
        app.buttons.matching(identifier: "Sign out").allElementsBoundByIndex.last!.tap()
        see("Not signed in")
    }
    func register(line: UInt = #line) {
        openPage()
        let b = app.webViews.buttons["Register"]
        if !b.waitForExistence(timeout: 30) { shot("missing"); XCTFail("no page\n" + app.debugDescription, line: line) }
        b.tap()
    }

    override func setUp() { continueAfterFailure = false }

    /// One test, as each step needs the one before.
    func testStepByStep() {
        control("reset=1")
        start()
        see("Not signed in"); see("3 not uploaded."); see("tap Register to connect this app"); shot("01-signed-out")

        button("Sign in").tap()                     // and change one's mind
        openPage()
        let cancel = app.webViews.links["Cancel"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 30), app.debugDescription)
        cancel.tap()
        see("Not signed in")
        XCTAssertFalse(app.webViews.firstMatch.waitForExistence(timeout: 3))

        // Sending when signed out signs in first, then goes on.
        control("lose=20000000&speed=12000000")
        button("Upload Walk").tap()
        register()
        see("Uploading 1 of 1", 30)
        notifications(true)
        see("Uploaded, CP-1", 90); see("2 not uploaded"); shot("03-two-left")

        // No connection: all of them wait, and go on by themselves.
        control("down=1&speed=0")
        button("Upload all 2").tap()
        see("The catalog isn\u{2019}t responding (503). Retrying while the app is open.", 60)
        XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == 'Waiting for the catalog'")).count, 2)
        shot("04-waiting")
        button("Done").tap(); see("Waiting for the catalog. 2 not uploaded"); shot("05-camera-waiting")
        button("Captures, 2 not uploaded").tap()
        control("down=0")
        see("All 3 uploaded", 60); shot("06-all-sent")

        // Deleted at the catalog: that one is not offered to be deleted here.
        control("delete=CP-2")
        button("All 3 uploaded").tap()
        see("complete, readable copies of 2 captures"); app.swipeUp(); shot("07-delete-the-sent")
        button("Delete uploaded captures").tap()
        see("2 captures deleted"); shot("08-deleted"); noQuestion()
        app.navigationBars.buttons.firstMatch.tap()
        see("1 uploaded")
        button("1 uploaded").tap(); signOut(); see("Uploaded, CP-2")

        // Signed in, but nobody gave it a grant.
        control("allow=0")
        button("Sign in").tap(); register()
        see("Ask the house owner for access.", 30); shot("09-not-in")
        button("1 uploaded").tap()
        button("Check again").tap()
        see("Access not granted yet"); button("Details").tap()
        see("agent:user:you@example.com:iphone:room-capture:*"); shot("10-ask-the-owner")
        control("allow=1")
        button("Check again").tap()
        gone("Ask the house owner"); app.navigationBars.buttons.firstMatch.tap()

        // Kept in the Keychain over a restart.
        app.terminate(); start()
        see("1 uploaded"); see("you@example.com")
    }

    /// The row says what is missing, too, and what was asked for goes on once it is there.
    func testRestart() {
        control("reset=1"); control("speed=1500000&allow=0")
        start()
        button("Upload Walk").tap(); register()
        see("1 waiting to upload", 30); shot("20-row-not-in")
        control("allow=1")
        button("3 not uploaded").tap()                  // the page asks by itself
        app.navigationBars.buttons.firstMatch.tap()
        see("Uploading 1 of 1", 30); notifications(false)
        button("Upload Photo, Jan 3").tap(); button("Upload Photo, Jan 1").tap()
        see("Uploading 1 of 3"); see("Uploading, "); 
        app.terminate(); start()
        see("3 not uploaded"); see("Resume upload (3)"); shot("21-after-a-restart")
        button("Resume upload (3)").tap()
        see("Uploading, ", 30)
        control("revoke=1")                         // the connection that is open is refused at its next request
        see("Sign in again", 60); see("3 waiting to upload"); shot("22-ended")
        button("Done").tap(); see("Upload stopped. 3 not uploaded") ; shot("23-camera-stopped")
        button("Captures").tap()
        control("speed=0")
        button("Sign in again").tap(); register()
        see("All 3 uploaded", 60); XCTAssertFalse(app.staticTexts["Sign in again"].exists); shot("24-went-on")
    }

    /// What the catalog cannot read stays on the phone, whatever was said before, and can be sent again. What it can read is not uploaded twice.
    func testBroken() {
        control("reset=1")
        start()
        button("Sign in").tap(); register()
        button("Upload all 3").tap()
        see("All 3 uploaded", 60); notifications(false)
        control("unread=CP-1"); control("fail=CP-2")
        button("All 3 uploaded").tap()
        see("a complete, readable copy of 1 capture"); see("2 uploaded captures will stay"); app.swipeUp(); shot("80-two-stay")
        control("unread=CP-3")                      // it turns bad between the list and the delete
        button("Delete uploaded captures").tap()
        see("Nothing was deleted. 1 capture was kept, because the catalog didn\u{2019}t confirm a complete, readable copy."); shot("81-nothing-deleted")
        app.navigationBars.buttons.firstMatch.tap()
        see("2 to upload again"); see("The uploaded file is damaged. Keep this copy and upload it again."); see("Uploaded, CP-2"); shot("82-send-again")
        XCTAssertEqual(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Upload again'")).count, 2)

        delete("Photo, Jan 3")                      // known to be unreadable: it stays
        see("Not deleted. The catalog can\u{2019}t read this photo."); noQuestion(); shot("83-not-deleted")
        see("2 to upload again"); XCTAssertTrue(button("Upload again, Photo, Jan 3").exists)
        gone("Not deleted.", 15)

        control("good=CP-3")                        // it can be read after all: nothing is sent
        button("Upload again, Photo, Jan 1").tap()
        gone("2 to upload again"); see("1 to upload again"); see("Uploaded, CP-3")
        control("down=1")
        button("Upload again, Photo, Jan 3").tap()
        see("Waiting for the catalog")
        app.terminate(); start()                    // and it is still wanted after a restart
        see("Resume upload (1)"); control("down=0")
        button("Resume upload (1)").tap()
        see("Uploaded, CP-4", 60); see("All 3 uploaded"); shot("84-sent-again")
        XCTAssertTrue(seen().contains("\"CP-1\"")); XCTAssertFalse(seen().contains("CP-5"))
        button("All 3 uploaded").tap()
        see("complete, readable copies of 2 captures"); control("good=CP-2"); app.swipeUp()
        button("Delete uploaded captures").tap()
        see("2 captures deleted"); button("Undo").tap(); gone("2 captures deleted")   // those it named, not the third
        app.navigationBars.buttons.firstMatch.tap(); see("All 3 uploaded")
        // What the catalog can no longer read is found out after the row has gone, and comes back, also when the page was closed at once.
        control("unread=CP-2"); delete("Walk"); see("Not deleted. The catalog can\u{2019}t read this walk."); see("1 to upload again")
        shot("88-came-back")
        button("Delete anyway").tap(); see("Walk deleted"); see("All 2 uploaded"); button("Undo").tap(); see("1 to upload again")
        control("down=1")                           // it cannot be asked: the deletion goes on
        delete("Photo, Jan 1"); see("Photo deleted"); gone("Photo deleted", 12)
        app.terminate(); start(); see("1 to upload again"); XCTAssertFalse(row("Photo, Jan 1").exists); XCTAssertTrue(row("Photo, Jan 3").exists)
    }

    /// The catalog can say that something is missing without saying what: the app has its own words for it.
    func testIncomplete() {
        control("reset=1")
        start()
        button("Sign in").tap(); register()
        button("Upload all 3").tap()
        see("All 3 uploaded", 60); notifications(false)
        control("part=CP-1")
        button("All 3 uploaded").tap(); see("1 uploaded capture will stay")
        app.navigationBars.buttons.firstMatch.tap()
        see("The catalog can\u{2019}t read all of it. Keep this copy."); shot("89-incomplete")
        XCTAssertFalse(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Upload again'")).firstMatch.exists)       // another zip would be the same
    }

    func row(_ title: String) -> XCUIElement { app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH %@", title + (title == "Walk" ? ", " : ""))).firstMatch }
    func delete(_ title: String, line: UInt = #line) {
        let r = row(title)
        if !r.waitForExistence(timeout: 10) { shot("missing"); XCTFail("no row \(title)", line: line) }
        r.swipeLeft(); app.buttons["Delete"].firstMatch.tap()
    }
    func noQuestion(line: UInt = #line) { XCTAssertEqual(app.alerts.count + app.sheets.count, 0, line: line) }

    /// Delete asks nothing and can be undone; a walk has a name, and it can be changed. The rest is in coretest.
    func testDelete() {
        control("reset=1")
        start()
        see("3 not uploaded."); shot("85-names")
        button("Walk, ").tap()
        let field = app.alerts.textFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5)); field.tap(); field.typeText(" and lamp"); app.alerts.buttons["Save"].tap()
        delete("Walk"); see("Walk deleted"); noQuestion(); see("2 not uploaded."); XCTAssertFalse(row("Walk").exists); shot("86-walk-deleted")
        button("Undo").tap(); see("3 not uploaded."); see("and lamp"); XCTAssertFalse(app.buttons["Undo"].exists)
        delete("Photo, Jan 3"); see("Photo deleted"); app.terminate(); start()
        see("2 not uploaded."); XCTAssertFalse(row("Photo, Jan 3").exists); see("and lamp")
        // The catalog can no longer read it: the row comes back and says so.
        button("Upload Photo, Jan 1").tap(); register(); see("Uploaded, CP-1", 60); notifications(false)
        control("unread=CP-1")
        delete("Photo, Jan 1"); see("Not deleted. The catalog can\u{2019}t read this photo."); see("Upload again"); shot("87-not-deleted")
    }

    /// Two houses: which one is asked, also when there was only one before, and said at every place.
    func testHouses() {
        control("reset=1")
        start()
        button("Upload Photo, Jan 3").tap(); register()
        see("Uploaded, CP-1", 60)
        control("sites=2&speed=3000000")
        button("Upload all 2").tap()
        see("Choose a house"); shot("30-which-house")
        button("Example Cabin").tap()
        see("to Example Cabin"); notifications(true, must: true, keep: "02-may-it-tell"); shot("31-sending-to")
        see("All 3 uploaded", 90); see("Uploaded to Example Cabin, CP-3"); shot("32-sent-to")
        button("Uploaded to Example Cabin, CP-3").tap()
        let safari = XCUIApplication(bundleIdentifier: "com.apple.mobilesafari")
        XCTAssertTrue(safari.wait(for: .runningForeground, timeout: 20)); Thread.sleep(forTimeInterval: 4); shot("33-in-the-catalog")

        // A phone that does not know it sent them, and the other house: the catalog says where they are.
        app.terminate(); start(["FORGET": "1"])
        button("3 not uploaded").tap(); see("Upload to"); signOut(keep: "35-sign-out")
        control("speed=0")
        button("Sign in").tap(); register()
        button("Upload all 3").tap()
        see("Choose a house")                 // after a sign-out, again
        button("Example House").tap()
        see("All 3 uploaded", 60); see("Already in Example Cabin, CP-3"); shot("34-already-in")
    }

    /// What the camera screen shows of it, and that a walk comes first.
    func testCamera() {
        control("reset=1"); control("speed=1500000")
        start()
        button("Sign in").tap(); register()
        see("3 not uploaded", 30); app.terminate()
        start(["WALK": "25,12"])
        button("Upload all 3").tap()
        see("Uploading, ", 30); notifications(false)
        button("Done").tap()
        Thread.sleep(forTimeInterval: 3); see("Take photo"); shot("40-camera-sending")
        see("Upload paused during the walk", 40); shot("41-a-walk-first")
        gone("Upload paused during the walk", 30); control("speed=0")
        button("Captures").tap()
        see("All 3 uploaded", 60)
    }

    /// Every start and stop of the camera, as the app wrote it down, in a simulator without one.
    func testCameraPauses() {
        control("reset=1")
        start(["SHOW": "idle", "CAMERA": "1"])
        func log(_ want: String, line: UInt = #line) {
            let t = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'camera:'")).firstMatch
            let same = expectation(for: NSPredicate(format: "label == %@", "camera: " + want), evaluatedWith: t)
            if XCTWaiter().wait(for: [same], timeout: 10) != .completed { shot("missing"); XCTFail("“\(t.exists ? t.label : "none")”, not “\(want)”", line: line) }
        }
        log("on")
        button("Help").tap(); see("Walks"); button("Done").tap()
        log("on off on")
        // What is opened from the list, and leaving the app meanwhile, do not bring it back.
        button("Captures").tap(); see("Not signed in")
        button("View Photo, Jan 3").tap()
        Thread.sleep(forTimeInterval: 2); shot("42-a-photo-over-the-list")
        XCUIDevice.shared.press(.home); Thread.sleep(forTimeInterval: 2); app.activate()
        // The system's close button has no name here, and the first tap may only bring it back.
        for _ in 0..<4 where !app.buttons["Sign in"].firstMatch.isHittable { Thread.sleep(forTimeInterval: 1.5); app.coordinate(withNormalizedOffset: .zero).withOffset(.init(dx: 38, dy: 84)).tap(); Thread.sleep(forTimeInterval: 1.5) }
        see("Not signed in"); button("Sign in").tap(); openPage()
        let cancel = app.webViews.links["Cancel"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 30), app.debugDescription); cancel.tap()
        see("Not signed in"); button("Done").tap()
        log("on off on off on")
        // Quickly, one after the other.
        var want = "on off on off on"
        for label in ["Help", "Captures", "Help", "Captures"] { button(label).tap(); button("Done").tap(); want += " off on" }
        log(want); see("Take photo"); shot("43-camera-back")
        // Pulled down halfway and let go, the page stays; pulled all the way, it closes.
        button("Help").tap(); let bar = app.navigationBars.firstMatch; XCTAssertTrue(bar.waitForExistence(timeout: 5))
        let top = bar.coordinate(withNormalizedOffset: .init(dx: 0.5, dy: 0.3))
        top.press(forDuration: 0.1, thenDragTo: top.withOffset(.init(dx: 0, dy: 90)), withVelocity: .slow, thenHoldForDuration: 0.5)
        XCTAssertTrue(bar.exists)
        top.press(forDuration: 0.1, thenDragTo: top.withOffset(.init(dx: 0, dy: 600)))
        log(want + " off on")
    }

    /// During a walk info gives a hint over the running camera and the list stays shut; afterwards both open as before.
    func testWalkHint() { walkHint("") }
    func testWalkHintLargeText() {
        app.launchArguments = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        walkHint("-large")
    }
    func walkHint(_ kind: String) {
        control("reset=1")
        start(["SHOW": "idle", "CAMERA": "1", "WALK": "6,40"])
        see("Take photo")
        XCTAssertTrue(app.buttons["Capture"].waitForExistence(timeout: 20)); shot("44-walk" + kind)       // not “Captures”
        let folder = button("Captures"), hint = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'ignore that one'")).firstMatch
        XCTAssertFalse(folder.isEnabled); folder.coordinate(withNormalizedOffset: .init(dx: 0.5, dy: 0.5)).tap()
        button("Help").tap()
        XCTAssertTrue(hint.waitForExistence(timeout: 3)); shot("45-walk-hint" + kind)
        let stop = button("Stop"), here = app.buttons["Capture"], aim = app.coordinate(withNormalizedOffset: .zero).withOffset(.init(dx: app.frame.midX, dy: (stop.frame.minY - 20 + here.frame.minY - 12) / 2))
        XCTAssertTrue(stop.isHittable && here.isHittable)
        XCTAssertGreaterThanOrEqual(here.frame.height, 60); XCTAssertGreaterThan(here.frame.minY - stop.frame.maxY, 200)
        XCTAssertFalse(hint.frame.intersects(stop.frame) || hint.frame.intersects(here.frame))
        XCTAssertFalse(hint.frame.insetBy(dx: -30, dy: -30).contains(aim.screenPoint), "\(hint.frame) \(aim.screenPoint)")
        button("Hide help").tap(); XCTAssertTrue(hint.waitForNonExistence(timeout: 2))
        button("Help").tap(); XCTAssertTrue(hint.waitForExistence(timeout: 3))
        XCTAssertTrue(hint.waitForNonExistence(timeout: 10))            // by itself
        XCTAssertTrue(app.staticTexts["camera: on"].exists)             // neither paused it
        see("Take photo", 40)
        button("Help").tap(); see("Aim and tap Capture"); shot("47-info" + kind); button("Done").tap()
        button("Captures").tap(); see("Not signed in"); button("Done").tap()
        XCTAssertTrue(app.staticTexts["camera: on off on off on"].waitForExistence(timeout: 10)); shot("46-after-the-walk" + kind)
    }

    func testLeaving() {
        control("reset=1"); control("speed=600000")
        start()
        button("Upload Walk").tap(); register()
        see("Uploading 1 of 1", 30); notifications(true, must: true)
        XCUIDevice.shared.press(.home)
        let note = springboard.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Upload paused. 3 not uploaded.'")).firstMatch
        XCTAssertTrue(note.waitForExistence(timeout: 90)); shot("50-paused")
        control("speed=0")
        note.tap()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 20))
        see("Uploaded, CP-1", 120)
    }

    func testLargeText() {
        control("reset=1")
        app.launchArguments = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        start()
        button("Sign in").tap(); register()
        see("3 not uploaded", 30); shot("60-large-list")
        button("Done").tap(); shot("61-large-camera")
    }

    /// The answer to the phone's own port has to arrive every time. Run it alone: fakes.sh test testManyTimes
    func testManyTimes() {
        control("reset=1")
        start()
        for n in 1...(Int(ProcessInfo.processInfo.environment["TIMES"] ?? "") ?? 12) {
            if n % 2 == 0 { app.terminate(); start() }
            button("Sign in").tap(); register()
            let t = Date()
            see("you@example.com", 20)
            print("sign-in \(n): \(String(format: "%.1f", Date().timeIntervalSince(t))) s after Register")
            button("3 not uploaded").tap(); signOut()
        }
    }

    /// The system's question for `what`, which has to be the only one there is.
    func answer(_ what: String, _ allow: Bool, line: UInt = #line) {
        let a = springboard.alerts.matching(NSPredicate(format: "label CONTAINS[c] %@", what)).firstMatch
        if !a.waitForExistence(timeout: 20) { shot("missing"); XCTFail("no question for the \(what)\n" + springboard.alerts.debugDescription, line: line) }
        a.buttons[allow ? "Allow" : "Don\u{2019}t Allow"].firstMatch.tap()
        XCTAssertTrue(a.waitForNonExistence(timeout: 10), line: line)
    }
    func welcome(_ name: String) {
        control("reset=1")
        start(["SHOW": "idle", "CAMERA": "1"])
        see("Welcome to Room Capture"); XCTAssertFalse(springboard.alerts.firstMatch.waitForExistence(timeout: 4))       // nothing is asked before Continue
        XCTAssertFalse(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'camera:'")).firstMatch.exists)       // nor does the camera run
        XCTAssertTrue(button("Continue").isHittable); shot(name)
    }

    /// First the welcome screen, then the camera, then the microphone. It is not shown again, and walks go without sound.
    func testFirstLaunch() {
        welcome("90-welcome")
        button("Continue").tap()
        answer("camera", true); answer("microphone", false)
        see("Take photo"); see("camera: on"); XCTAssertFalse(app.buttons["Continue"].exists)
        button("Start walk").tap()
        let a = app.alerts["Microphone access is off"]
        XCTAssertTrue(a.waitForExistence(timeout: 5) && a.buttons["Open Settings"].exists); shot("91-no-microphone"); a.buttons["Start walk"].tap()
        button("Start walk").tap(); XCTAssertFalse(a.waitForExistence(timeout: 3))     // said once
        app.terminate(); start(["SHOW": "walk"])
        see("Microphone off. No audio is recorded."); XCTAssertFalse(app.staticTexts["Welcome to Room Capture"].exists); shot("92-walk-without-sound")
        app.terminate(); start(["SHOW": "idle"])
        see("Take photo"); XCTAssertFalse(springboard.alerts.firstMatch.exists)
        button("Help").tap(); app.swipeUp(); app.swipeUp(); button("Welcome screen").tap()
        see("Welcome to Room Capture"); XCTAssertFalse(app.buttons["Continue"].exists); shot("93-welcome-from-help")
    }

    func testFirstLargeText() {
        app.launchArguments = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        welcome("94-welcome-large")
        let last = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Captures stay on this iPhone'")).firstMatch, go = button("Continue")
        for _ in 0..<8 where last.frame.maxY > go.frame.minY { app.swipeUp() }
        XCTAssertLessThanOrEqual(last.frame.maxY, go.frame.minY); XCTAssertTrue(go.isHittable); shot("95-welcome-large-end")
        go.tap(); answer("camera", true); answer("microphone", true)
        see("Take photo")
    }

    /// Without the camera nothing starts, and the way to Settings is there.
    func testFirstNoCamera() {
        welcome("96-welcome")
        button("Continue").tap(); answer("camera", false); answer("microphone", true)
        see("Camera access is off"); XCTAssertTrue(button("Open Settings").isHittable)
        XCTAssertFalse(button("Take photo").isEnabled || button("Start walk").isEnabled); XCTAssertFalse(app.staticTexts["camera: on"].exists); shot("97-no-camera")
        button("Captures").tap(); see("Not signed in")
    }

    func testCode() {
        control("reset=1")
        start()
        if app.buttons["Sign in again"].waitForExistence(timeout: 5) { button("Sign in again").tap() } else { button("Sign in").tap() }
        openPage()
        let done = app.buttons.matching(NSPredicate(format: "label IN {'Cancel','Close'}")).firstMatch
        XCTAssertTrue(done.waitForExistence(timeout: 20), app.debugDescription); done.tap()
        see("Sign-in wasn\u{2019}t finished"); shot("70-closed")
        button("Sign in with a code").tap()
        shot("71-code")
        button("Open sign-in page").tap(); register()
        see("Paste this code");               // not photographed: the code is on it
        let code = app.webViews.staticTexts.matching(NSPredicate(format: "label MATCHES '[A-Za-z0-9_-]{43}'")).firstMatch
        XCTAssertTrue(code.waitForExistence(timeout: 10)); let typed = code.label
        app.buttons["Close"].firstMatch.tap()
        let field = app.secureTextFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 10)); field.tap(); field.typeText(typed)
        shot("72-code-typed")
        app.collectionViews.buttons.matching(NSPredicate(format: "label == 'Sign in'")).allElementsBoundByIndex.last!.tap()
        see("you@example.com", 20)
    }
}

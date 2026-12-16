import XCTest

/// Typing in one burst lands every character, in order, in every text field the app's models know about
/// (B-144-9: the cursor fell one character behind, because each field was fed its own text back from its
/// model a frame or more later).
final class TypingUITests: XCTestCase {
    private let fakeBusArgument = "-StruggleBusFakeBus"
    private let sentence = "hello world, typed in order"

    override func setUp() {
        continueAfterFailure = false
    }

    @MainActor
    func testHumansComposerKeepsTypedTextInOrder() {
        let app = enrolled()
        tap(app, "Humans")
        tap(app, "All of #humans")
        waitFor(app, "Windows 1.7.33 shipped", contains: true)
        let composer = assertTypesInOrder(app, "humans-composer", sentence)

        // Reply keeps the draft; typing on after it carries on at the end. The keyboard hides the bubble first.
        let bubble = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Only the grant is kept")).firstMatch
        if !bubble.waitForExistence(timeout: 3) {
            let hide = app.keyboards.buttons["Hide keyboard"]
            if hide.exists { hide.tap() }
        }
        // Or scroll the chat up from just above the composer until the bubble shows.
        for _ in 0..<4 where !bubble.waitForExistence(timeout: 2) {
            composer.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: -2))
                .press(forDuration: 0.1, thenDragTo: composer.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: -5)))
        }
        XCTAssertTrue(bubble.waitForExistence(timeout: 10), "the bubble to reply to is not shown")
        bubble.press(forDuration: 1.2)
        tap(app, "Reply")
        waitFor(app, "Replying to busdev-app4")
        let more = " and more after reply"
        composer.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.5)).tap()
        app.typeText(more)
        assertValue(composer, sentence + more, "humans-composer after reply")
        app.terminate()
    }

    @MainActor
    func testMonitorSearchesKeepTypedTextInOrder() {
        let app = enrolled()
        tap(app, "Monitor")
        assertTypesInOrder(app, "monitor-search", sentence)
        assertTypesInOrder(app, "agent-search", "busdev typed in order")
        app.terminate()
    }

    /// The fake bus is a fresh install on every launch, so the app opens on Enrol.
    @MainActor
    func testEnrolPasteBoxKeepsTypedTextInOrder() {
        let app = launch()
        waitFor(app, "Enrol this iPad", timeout: 60)
        assertTypesInOrder(app, "enrol-payload", sentence)
        app.terminate()
    }

    @MainActor
    @discardableResult
    private func assertTypesInOrder(_ app: XCUIApplication, _ tag: String, _ typed: String) -> XCUIElement {
        let found = app.descendants(matching: .any).matching(identifier: tag).firstMatch
        XCTAssertTrue(found.waitForExistence(timeout: 30), "no field \(tag)")
        found.tap()
        app.typeText(typed)
        assertValue(found, typed, tag)
        return found
    }

    /// The field's value as VoiceOver reads it, which can trail the last keystroke by a moment.
    @MainActor
    private func assertValue(_ field: XCUIElement, _ expected: String, _ name: String) {
        let settled = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", expected), object: field)
        if XCTWaiter().wait(for: [settled], timeout: 5) != .completed {
            XCTAssertEqual(field.value as? String, expected, name)
        }
    }

    /// Enrolled by scanning the fake bus's own code; it opens on Monitor.
    @MainActor
    private func enrolled() -> XCUIApplication {
        let app = launch()
        waitFor(app, "Enrol this iPad", timeout: 60)
        tap(app, "Scan the QR code")
        waitFor(app, "chris-ipad")
        tap(app, "Enrol")
        waitFor(app, "old-worker")
        return app
    }

    @MainActor
    private func launch() -> XCUIApplication {
        XCUIDevice.shared.orientation = .landscapeLeft
        let app = XCUIApplication()
        app.launchArguments = [fakeBusArgument]
        app.launch()
        return app
    }

    @MainActor
    private func element(_ app: XCUIApplication, _ label: String, contains: Bool = false) -> XCUIElement {
        let predicate = contains
            ? NSPredicate(format: "label CONTAINS %@", label)
            : NSPredicate(format: "label == %@ OR identifier == %@", label, label)
        let button = app.buttons.matching(predicate).firstMatch
        return button.exists ? button : app.descendants(matching: .any).matching(predicate).firstMatch
    }

    @MainActor
    private func waitFor(_ app: XCUIApplication, _ label: String, contains: Bool = false, timeout: TimeInterval = 30) {
        XCTAssertTrue(element(app, label, contains: contains).waitForExistence(timeout: timeout), "\"\(label)\" never appeared")
    }

    @MainActor
    private func tap(_ app: XCUIApplication, _ label: String) {
        waitFor(app, label)
        let target = element(app, label)
        if target.isHittable {
            target.tap()
        } else {
            target.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
    }
}

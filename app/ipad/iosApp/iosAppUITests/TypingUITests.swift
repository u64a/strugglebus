import XCTest

/// Typing in one burst lands every character, in order (B-144-9: the Humans composer's cursor fell one
/// character behind, because the field was fed its own text back from the model a frame or more later).
final class TypingUITests: XCTestCase {
    private let fakeBusArgument = "-StruggleBusFakeBus"

    override func setUp() {
        continueAfterFailure = false
    }

    @MainActor
    func testHumansComposerKeepsTypedTextInOrder() {
        let app = enrolled()
        tap(app, "Humans")
        tap(app, "All of #humans")
        waitFor(app, "Windows 1.7.33 shipped", contains: true)

        let typed = "hello world, typed in order"
        let composer = field(app, "humans-composer")
        composer.tap()
        app.typeText(typed)
        XCTAssertEqual(composer.value as? String, typed)

        // Reply keeps the draft; typing on after it carries on at the end.
        let bubble = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Only the grant is kept")).firstMatch
        XCTAssertTrue(bubble.waitForExistence(timeout: 10))
        bubble.press(forDuration: 1.2)
        tap(app, "Reply")
        waitFor(app, "Replying to busdev-app4")
        let more = " and more after reply"
        composer.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.5)).tap()
        app.typeText(more)
        XCTAssertEqual(composer.value as? String, typed + more)
        app.terminate()
    }

    @MainActor
    func testMonitorSearchKeepsTypedTextInOrder() {
        let app = enrolled()
        tap(app, "Monitor")
        let typed = "hello world, typed in order"
        let search = field(app, "monitor-search")
        search.tap()
        app.typeText(typed)
        XCTAssertEqual(search.value as? String, typed)
        app.terminate()
    }

    /// The fake bus, enrolled by scanning its own code; it opens on Monitor.
    @MainActor
    private func enrolled() -> XCUIApplication {
        XCUIDevice.shared.orientation = .landscapeLeft
        let app = XCUIApplication()
        app.launchArguments = [fakeBusArgument]
        app.launch()
        waitFor(app, "Enrol this iPad", timeout: 60)
        tap(app, "Scan the QR code")
        waitFor(app, "chris-ipad")
        tap(app, "Enrol")
        waitFor(app, "old-worker")
        return app
    }

    @MainActor
    private func field(_ app: XCUIApplication, _ tag: String) -> XCUIElement {
        let found = app.descendants(matching: .any).matching(identifier: tag).firstMatch
        XCTAssertTrue(found.waitForExistence(timeout: 30), "no field \(tag)")
        return found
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

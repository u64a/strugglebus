import XCTest

/// Photographs every screen in light and dark, in landscape and portrait, against the fake bus
/// (CI exports the screenshots to the ipad-screenshots artifact).
///
/// The fake bus is a Ktor mock engine inside the app, chosen by the `-StruggleBusFakeBus` launch
/// argument that only this target passes. It is compiled in only when Gradle runs with
/// `-PstrugglebusFakeBus=true` (the ipad workflow's build-for-testing step), and never in Release.
final class LaunchScreenshotTests: XCTestCase {
    private let fakeBusArgument = "-StruggleBusFakeBus"

    override func setUp() {
        continueAfterFailure = false
    }

    @MainActor
    func testEveryScreenInLight() {
        photographEveryScreen(appearance: .light, prefix: "light")
    }

    @MainActor
    func testEveryScreenInDark() {
        photographEveryScreen(appearance: .dark, prefix: "dark")
    }

    /// An iPad enrolled before, with #humans cached two hours ago, that can't reach the bus (`-StruggleBusOffline`):
    /// Humans shows the cached messages and how old they are.
    @MainActor
    func testHumansOffline() {
        for (appearance, prefix) in [(XCUIDevice.Appearance.light, "light"), (.dark, "dark")] {
            XCUIDevice.shared.appearance = appearance
            XCUIDevice.shared.orientation = .landscapeLeft
            let app = XCUIApplication()
            app.launchArguments = [fakeBusArgument, "-StruggleBusOffline", "-StruggleBusTheme", appearance == .dark ? "DARK" : "LIGHT"]
            app.launch()
            sleep(2) // let the rotation finish before the screenshot
            tap(app, "Humans")
            tap(app, "All of #humans")
            waitFor(app, "Windows 1.7.33 shipped", contains: true)
            waitFor(app, "As of", contains: true)
            waitFor(app, "not connected", contains: true)
            keep(app, "\(prefix)-09-humans-offline-landscape")
            app.terminate()
        }
    }

    @MainActor
    private func photographEveryScreen(appearance: XCUIDevice.Appearance, prefix: String) {
        XCUIDevice.shared.appearance = appearance
        XCUIDevice.shared.orientation = .portrait
        let app = XCUIApplication()
        app.launchArguments = [fakeBusArgument, "-StruggleBusTheme", appearance == .dark ? "DARK" : "LIGHT"]
        app.launch()

        // Enrol: the first run, then the scanned code's preview (the fake bus's camera reads its own code).
        waitFor(app, "Enrol this iPad", timeout: 60)
        keep(app, "\(prefix)-01-enrol")
        tap(app, "Scan the QR code")
        waitFor(app, "chris-ipad")
        keep(app, "\(prefix)-02-enrol-preview")
        tap(app, "Enrol")

        // Enrolling opens on Monitor, its agent list already filled in without typing: only Monitor lists
        // agents, and "old-worker" is never seen, so it is listed last and appears in no message.
        waitFor(app, "old-worker")

        for (orientation, name) in [(UIDeviceOrientation.landscapeLeft, "landscape"), (.portrait, "portrait")] {
            XCUIDevice.shared.orientation = orientation
            sleep(2) // let the rotation finish before the first screenshot
            tap(app, "Monitor")
            waitFor(app, "old-worker")
            keep(app, "\(prefix)-03-monitor-\(name)")

            tap(app, "Humans")
            tap(app, "All of #humans")
            waitFor(app, "Windows 1.7.33 shipped", contains: true)
            keep(app, "\(prefix)-04-humans-\(name)")
            if orientation == .landscapeLeft {
                // Long-press a bubble for Copy and Reply; Reply puts "Replying to …" above the composer. The
                // message is a reply, so it has no row in the list of conversations to be confused with.
                let bubble = "Only the grant is kept"
                if openMenu(app, on: bubble) {
                    keep(app, "\(prefix)-05-humans-menu-\(name)")
                    tap(app, "Reply")
                    waitFor(app, "Replying to busdev-app4")
                    keep(app, "\(prefix)-05-humans-reply-\(name)")
                }
                // The composer starts empty after Reply (the banner carries the link): write the reply by hand.
                tap(app, "Message #humans")
                typeSlowly(app, "Thanks")
                // The first reply asks for the device owner's password. Nothing is typed: the dialog is cancelled.
                tap(app, "Send")
                waitFor(app, "Allow replies from this iPad")
                keep(app, "\(prefix)-05-humans-password-\(name)")
                tap(app, "Cancel")
                if element(app, "Cancel reply").exists { tap(app, "Cancel reply") }
            }

            tap(app, "Hosts")
            waitFor(app, "devbox2", contains: true)
            keep(app, "\(prefix)-06-hosts-\(name)")

            tap(app, "Status")
            waitFor(app, "0.2.95", contains: true)
            keep(app, "\(prefix)-07-status-\(name)")

            tap(app, "Settings")
            waitFor(app, "Sign out")
            keep(app, "\(prefix)-08-settings-\(name)")
        }
        app.terminate()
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
    private func openMenu(_ app: XCUIApplication, on text: String) -> Bool {
        let bubble = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch
        guard bubble.waitForExistence(timeout: 10) else { return false }
        bubble.press(forDuration: 1.2)
        return element(app, "Reply").waitForExistence(timeout: 5)
    }

    /// Compose's text field drops keys that arrive in one burst, so one at a time.
    @MainActor
    private func typeSlowly(_ app: XCUIApplication, _ text: String) {
        for character in text {
            app.typeText(String(character))
            usleep(250_000)
        }
    }

    @MainActor
    private func waitFor(_ app: XCUIApplication, _ label: String, contains: Bool = false, timeout: TimeInterval = 30) {
        let shown = element(app, label, contains: contains).waitForExistence(timeout: timeout)
        if !shown { keep(app, "missing-\(label)") }
        XCTAssertTrue(shown, "\"\(label)\" never appeared")
    }

    @MainActor
    private func tap(_ app: XCUIApplication, _ label: String) {
        waitFor(app, label)
        let target = element(app, label)
        if target.isHittable {
            target.tap()
        } else {
            // Compose can expose a control's text, not the control, under the label: tap where the text is.
            target.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
    }

    @MainActor
    private func keep(_ app: XCUIApplication, _ name: String) {
        // The whole screen: app.screenshot() crops a landscape app into a portrait frame on the simulator.
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}

import XCTest

/// Launches the app on the iPad simulator and keeps a screenshot in each orientation
/// (CI exports them to the ipad-screenshots artifact).
final class LaunchScreenshotTests: XCTestCase {
    override func setUp() {
        continueAfterFailure = false
    }

    @MainActor
    func testLaunchShowsThePlaceholderScreen() {
        let app = XCUIApplication()
        XCUIDevice.shared.orientation = .portrait
        app.launch()

        let notEnrolled = app.descendants(matching: .any)
            .matching(NSPredicate(format: "label == %@", "Not enrolled"))
            .firstMatch
        let shown = notEnrolled.waitForExistence(timeout: 60)
        keepScreenshot(of: app, named: "launch-portrait")
        XCTAssertTrue(shown, "The placeholder screen's \"Not enrolled\" never appeared")

        XCUIDevice.shared.orientation = .landscapeLeft
        let window = app.windows.firstMatch
        let landscape = XCTNSPredicateExpectation(
            predicate: NSPredicate { _, _ in window.frame.width > window.frame.height },
            object: nil
        )
        XCTAssertEqual(XCTWaiter().wait(for: [landscape], timeout: 30), .completed, "The app never turned to landscape")
        // Let the rotation animation finish, so the screenshot isn't taken mid-turn.
        Thread.sleep(forTimeInterval: 2)
        XCTAssertTrue(notEnrolled.waitForExistence(timeout: 30))
        keepScreenshot(of: app, named: "launch-landscape")
    }

    @MainActor
    private func keepScreenshot(of app: XCUIApplication, named name: String) {
        // The whole screen as shown: the app element's own screenshot is cropped in portrait coordinates
        // once the device turns to landscape.
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}

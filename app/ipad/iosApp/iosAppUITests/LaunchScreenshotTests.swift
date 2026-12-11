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
        XCTAssertTrue(notEnrolled.waitForExistence(timeout: 30))
        keepScreenshot(of: app, named: "launch-landscape")
    }

    @MainActor
    private func keepScreenshot(of app: XCUIApplication, named name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}

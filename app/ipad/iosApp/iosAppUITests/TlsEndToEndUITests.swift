import CryptoKit
import XCTest

/// The shipped app's own network path, end to end: no fake bus, so MobileApi and DarwinPinnedClientFactory
/// in the real app bundle (its Info.plist, its App Transport Security) enrol against the ipad workflow's TLS
/// server for bus.example.test:8443, which presents a live-shaped leaf + issuing CA and never the root.
/// The enrolment payload's CA is that root, so it is the client's only anchor, as on an enrolled iPad.
///
/// The workflow passes the root (base64 DER) as TEST_RUNNER_STRUGGLEBUS_TLS_E2E_ROOT; without it the test is
/// skipped. TEST_RUNNER_STRUGGLEBUS_TLS_E2E_PORT picks another of the workflow's servers (default 8443). The
/// payload reaches Enrol's field through `-StruggleBusEnrolmentPayload`, which only a build with the UI tests'
/// fake bus compiled in (never Release) reads.
final class TlsEndToEndUITests: XCTestCase {
    override func setUp() {
        continueAfterFailure = false
    }

    @MainActor
    func testTheRealAppEnrolsOverTlsWithTheRootAsItsOnlyAnchor() throws {
        guard let rootBase64 = ProcessInfo.processInfo.environment["STRUGGLEBUS_TLS_E2E_ROOT"],
              let root = Data(base64Encoded: rootBase64) else {
            throw XCTSkip("No STRUGGLEBUS_TLS_E2E_ROOT: the workflow's TLS server is not running.")
        }
        let port = ProcessInfo.processInfo.environment["STRUGGLEBUS_TLS_E2E_PORT"] ?? "8443"
        let payload: [String: Any] = [
            "version": 1,
            "base_url": "https://bus.example.test:\(port)",
            "ca_der": rootBase64,
            "ca_sha256": SHA256.hash(data: root).map { String(format: "%02x", $0) }.joined(),
            "device_label": "TLS e2e",
            "enrollment": "sbme1_tls-e2e-not-a-token",
            "expires_at": ISO8601DateFormatter().string(from: Date().addingTimeInterval(240)),
        ]
        let json = String(
            decoding: try JSONSerialization.data(withJSONObject: payload, options: [.withoutEscapingSlashes]),
            as: UTF8.self
        )

        let app = XCUIApplication()
        app.launchArguments = ["-StruggleBusEnrolmentPayload", json]
        app.launch()

        tap(app, "Check the payload", timeout: 60)
        tap(app, "Enrol", timeout: 30)

        // Enrolled: the app leaves Enrol for its sidebar. Otherwise the error Enrol shows is the result.
        let enrolled = element(app, "Status").waitForExistence(timeout: 60)
        let screen = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        screen.name = "tls-e2e-after-enrol"
        screen.lifetime = .keepAlways
        add(screen)
        if !enrolled {
            let texts = app.staticTexts.allElementsBoundByIndex.map(\.label).filter { !$0.isEmpty }
            XCTFail("The app did not enrol over TLS. The screen says: \(texts.joined(separator: " | "))")
        }
        app.terminate()
    }

    @MainActor
    private func element(_ app: XCUIApplication, _ label: String) -> XCUIElement {
        let predicate = NSPredicate(format: "label == %@ OR identifier == %@", label, label)
        let button = app.buttons.matching(predicate).firstMatch
        return button.exists ? button : app.descendants(matching: .any).matching(predicate).firstMatch
    }

    @MainActor
    private func tap(_ app: XCUIApplication, _ label: String, timeout: TimeInterval) {
        let target = element(app, label)
        XCTAssertTrue(target.waitForExistence(timeout: timeout), "\"\(label)\" never appeared")
        if target.isHittable {
            target.tap()
        } else {
            target.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
    }
}

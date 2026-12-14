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
    func testRefusesALeafForAnotherName() throws {
        try assertRefused(port: "8444")
    }

    @MainActor
    func testRefusesAChainFromAnotherCa() throws {
        try assertRefused(port: "8445")
    }

    @MainActor
    func testRefusesATls12OnlyServer() throws {
        try assertRefused(port: "8447")
    }

    /// The refusal tests run first (XCTest's alphabetical order): enrolment is saved in the Keychain, and an
    /// enrolled app opens on its saved bus rather than Enrol.
    @MainActor
    private func assertRefused(port: String) throws {
        let app = try launchWithPayload(port: port)
        tap(app, "Check the payload", timeout: 60)
        tap(app, "Enrol", timeout: 30)
        let refusal = app.staticTexts.matching(
            NSPredicate(format: "label CONTAINS %@ OR label CONTAINS %@", "wasn't accepted", "trust handler")
        ).firstMatch
        XCTAssertTrue(refusal.waitForExistence(timeout: 60), "no refusal shown for port \(port)")
        XCTAssertFalse(element(app, "Status").exists, "the app enrolled against port \(port)")
        app.terminate()
    }

    @MainActor
    func testTheRealAppEnrolsOverTlsWithTheRootAsItsOnlyAnchor() throws {
        let port = ProcessInfo.processInfo.environment["STRUGGLEBUS_TLS_E2E_PORT"] ?? "8443"
        let app = try launchWithPayload(port: port)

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
    private func launchWithPayload(port: String) throws -> XCUIApplication {
        guard let rootBase64 = ProcessInfo.processInfo.environment["STRUGGLEBUS_TLS_E2E_ROOT"],
              let root = Data(base64Encoded: rootBase64) else {
            throw XCTSkip("No STRUGGLEBUS_TLS_E2E_ROOT: the workflow's TLS server is not running.")
        }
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
        return app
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

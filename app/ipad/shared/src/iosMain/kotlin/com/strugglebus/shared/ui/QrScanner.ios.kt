@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.UIKitView
import kotlinx.cinterop.ExperimentalForeignApi
import platform.AVFoundation.AVAuthorizationStatusAuthorized
import platform.AVFoundation.AVAuthorizationStatusNotDetermined
import platform.AVFoundation.AVCaptureConnection
import platform.AVFoundation.AVCaptureDevice
import platform.AVFoundation.AVCaptureDeviceInput
import platform.AVFoundation.AVCaptureMetadataOutput
import platform.AVFoundation.AVCaptureMetadataOutputObjectsDelegateProtocol
import platform.AVFoundation.AVCaptureOutput
import platform.AVFoundation.AVCaptureSession
import platform.AVFoundation.AVCaptureVideoPreviewLayer
import platform.AVFoundation.AVLayerVideoGravityResizeAspectFill
import platform.AVFoundation.AVMediaTypeVideo
import platform.AVFoundation.AVMetadataMachineReadableCodeObject
import platform.AVFoundation.AVMetadataObjectTypeQRCode
import platform.AVFoundation.authorizationStatusForMediaType
import platform.AVFoundation.requestAccessForMediaType
import platform.CoreGraphics.CGRectMake
import platform.UIKit.UIColor
import platform.UIKit.UIView
import platform.darwin.DISPATCH_QUEUE_PRIORITY_DEFAULT
import platform.darwin.NSObject
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_global_queue
import platform.darwin.dispatch_get_main_queue

actual fun platformQrScanner(): QrScanner = AvFoundationQrScanner

/** The camera's QR reader on AVFoundation: a capture session with a metadata output for QR codes. */
object AvFoundationQrScanner : QrScanner {
    override val isAvailable: Boolean
        get() = AVCaptureDevice.defaultDeviceWithMediaType(AVMediaTypeVideo) != null

    @Composable
    override fun Viewfinder(onCode: (String) -> Unit, onError: (String) -> Unit, modifier: Modifier) {
        val currentOnCode by rememberUpdatedState(onCode)
        val currentOnError by rememberUpdatedState(onError)
        val camera = remember { QrCamera({ currentOnCode(it) }, { currentOnError(it) }) }
        DisposableEffect(camera) {
            camera.start()
            onDispose { camera.stop() }
        }
        UIKitView(factory = { camera.view }, modifier = modifier)
    }
}

private class PreviewView : UIView(frame = CGRectMake(0.0, 0.0, 0.0, 0.0)) {
    var preview: AVCaptureVideoPreviewLayer? = null

    override fun layoutSubviews() {
        super.layoutSubviews()
        preview?.setFrame(bounds)
    }
}

private class QrCamera(private val onCode: (String) -> Unit, private val onError: (String) -> Unit) {
    val view = PreviewView().apply { backgroundColor = UIColor.blackColor }
    private val session = AVCaptureSession()
    private val delegate = QrDelegate { code -> onCode(code) }
    private var stopped = false

    fun start() {
        when (AVCaptureDevice.authorizationStatusForMediaType(AVMediaTypeVideo)) {
            AVAuthorizationStatusAuthorized -> configure()
            AVAuthorizationStatusNotDetermined -> AVCaptureDevice.requestAccessForMediaType(AVMediaTypeVideo) { granted ->
                dispatch_async(dispatch_get_main_queue()) {
                    if (stopped) return@dispatch_async
                    if (granted) configure() else onError(DENIED)
                }
            }
            else -> onError(DENIED)
        }
    }

    fun stop() {
        stopped = true
        val running = session
        dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT.toLong(), 0u)) { running.stopRunning() }
    }

    private fun configure() {
        val device = AVCaptureDevice.defaultDeviceWithMediaType(AVMediaTypeVideo)
        val input = device?.let { AVCaptureDeviceInput.deviceInputWithDevice(it, null) }
        if (input == null || !session.canAddInput(input)) {
            onError(NO_CAMERA)
            return
        }
        session.addInput(input)
        val output = AVCaptureMetadataOutput()
        if (!session.canAddOutput(output)) {
            onError(NO_CAMERA)
            return
        }
        session.addOutput(output)
        output.setMetadataObjectsDelegate(delegate, dispatch_get_main_queue())
        output.metadataObjectTypes = listOf(AVMetadataObjectTypeQRCode)

        val preview = AVCaptureVideoPreviewLayer(session = session)
        preview.videoGravity = AVLayerVideoGravityResizeAspectFill
        preview.setFrame(view.bounds)
        view.layer.addSublayer(preview)
        view.preview = preview

        val running = session
        dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT.toLong(), 0u)) { running.startRunning() }
    }

    private companion object {
        const val DENIED = "Camera access is off for this app. Allow it in Settings, or paste the payload."
        const val NO_CAMERA = "The camera could not be started. Paste the payload instead."
    }
}

/** Hands on the first QR code's text, once. Called on the main queue. */
private class QrDelegate(private val onCode: (String) -> Unit) : NSObject(), AVCaptureMetadataOutputObjectsDelegateProtocol {
    private var done = false

    override fun captureOutput(output: AVCaptureOutput, didOutputMetadataObjects: List<*>, fromConnection: AVCaptureConnection) {
        if (done) return
        val code = didOutputMetadataObjects
            .filterIsInstance<AVMetadataMachineReadableCodeObject>()
            .firstOrNull { it.type == AVMetadataObjectTypeQRCode }
            ?.stringValue
            ?: return
        done = true
        onCode(code)
    }
}

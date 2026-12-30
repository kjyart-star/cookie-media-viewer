// 파인더 썸네일 확장: macOS 가 스스로 썸네일을 못 만드는 영상(mkv·webm·avi·flv)을 앱이 묶은 ffmpeg 로 그린다.
// 만들지 못하면 오류를 돌려줘 기본 아이콘이 나오게 한다.
import CoreGraphics
import Foundation
import QuickLookThumbnailing
import os

private let log = Logger(subsystem: "com.appleseed.cookiemediaviewer.thumbnail", category: "thumbnail")
private let limitSeconds = 5.0

private struct Failed: LocalizedError {
    let errorDescription: String?
}

/// 답은 한 번만: 디코더가 시간 제한을 넘기면 감시 타이머가 대신 오류를 돌려준다
private final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false
    func claim() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if done { return false }
        done = true
        return true
    }
}

@objc(CMVThumbnailProvider)
final class CMVThumbnailProvider: QLThumbnailProvider {
    override func provideThumbnail(for request: QLFileThumbnailRequest,
                                   _ handler: @escaping (QLThumbnailReply?, Error?) -> Void) {
        let once = Once()
        DispatchQueue.global().asyncAfter(deadline: .now() + limitSeconds + 1) {
            if once.claim() { handler(nil, Failed(errorDescription: "timeout")) }
        }
        let url = request.fileURL
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }

        let scale = request.scale
        var pixels: UnsafeMutablePointer<UInt8>?
        var w: Int32 = 0, h: Int32 = 0
        var reason = [CChar](repeating: 0, count: 128)
        let rc = cmv_thumbnail(url.path, Int32(request.maximumSize.width * scale), Int32(request.maximumSize.height * scale),
                               limitSeconds, &pixels, &w, &h, &reason, 128)
        var image: CGImage?
        if rc == 0, let pixels {
            let data = Data(bytesNoCopy: pixels, count: Int(w) * Int(h) * 4, deallocator: .free)
            if let provider = CGDataProvider(data: data as CFData) {
                image = CGImage(width: Int(w), height: Int(h), bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: Int(w) * 4,
                                space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                                provider: provider, decode: nil, shouldInterpolate: true, intent: .defaultIntent)
            }
        }
        if !once.claim() { return }
        guard let image else {
            let why = reason.withUnsafeBufferPointer { String(cString: $0.baseAddress!) }
            log.notice("no thumbnail: \(why, privacy: .public)")
            handler(nil, Failed(errorDescription: why))
            return
        }
        let size = CGSize(width: CGFloat(w) / scale, height: CGFloat(h) / scale)
        handler(QLThumbnailReply(contextSize: size, drawing: { context in
            context.draw(image, in: context.boundingBoxOfClipPath)
            return true
        }), nil)
    }
}

import AVFoundation
import Photos
import UIKit
import WebKit

/// Layar utama: web app Clip Agent dari laptop di dalam WKWebView, ditambah fitur khusus iPhone:
/// sambung lewat QR, simpan video ke Foto, dialog konfirmasi, salin teks, dan link YouTube dari clipboard.
final class WebViewController: UIViewController, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate {
    /// Link clipagent://… yang membuka aplikasi sebelum layar siap.
    var pendingAppURL: URL?

    private var web: WKWebView!
    private let refresher = UIRefreshControl()
    private var pendingSource: String?
    private var downloads: [WKDownload: URL] = [:]
    private var handledPasteboardChange = -1
    private var banner: UIView?
    private var toastLabel: UILabel?

    private static let paper = UIColor { $0.userInterfaceStyle == .dark
        ? UIColor(red: 0x12 / 255, green: 0x11 / 255, blue: 0x28 / 255, alpha: 1)
        : UIColor(red: 0xED / 255, green: 0xEF / 255, blue: 0xF5 / 255, alpha: 1) }
    private static let violet = UIColor { $0.userInterfaceStyle == .dark
        ? UIColor(red: 0x8F / 255, green: 0x7D / 255, blue: 0xFF / 255, alpha: 1)
        : UIColor(red: 0x4A / 255, green: 0x2F / 255, blue: 0xE6 / 255, alpha: 1) }

    /// Jembatan JS: window.ClipAgentApp (sama seperti aplikasi Android) + navigator.clipboard di halaman http.
    private static let bridgeJS = """
    (function () {
      if (window.ClipAgentApp) return;
      var post = function (m) { try { window.webkit.messageHandlers.app.postMessage(m); } catch (e) {} };
      window.ClipAgentApp = {
        platform: "ios",
        connect: function (server, code) { post({ cmd: "connect", server: String(server || ""), code: String(code || "") }); },
        changeServer: function () { post({ cmd: "changeServer" }); },
        retry: function () { post({ cmd: "retry" }); },
        scan: function () { post({ cmd: "scan" }); }
      };
      if (!navigator.clipboard) {
        try {
          Object.defineProperty(navigator, "clipboard", { configurable: true, value: {
            writeText: function (t) { post({ cmd: "copy", text: String(t) }); return Promise.resolve(); },
            readText: function () { return Promise.reject(new Error("Tidak diizinkan")); }
          } });
        } catch (e) {}
      }
    })();
    """

    // MARK: - Tampilan

    override func loadView() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()                  // cookie akses tetap tersimpan
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.applicationNameForUserAgent = "Mobile/15E148 Safari/604.1 ClipAgentApp/1.0 iOS"
        let controller = WKUserContentController()
        controller.add(WeakScriptHandler(self), name: "app")
        controller.addUserScript(WKUserScript(source: Self.bridgeJS, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.userContentController = controller

        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true
        web.isOpaque = false
        web.backgroundColor = Self.paper
        web.scrollView.backgroundColor = Self.paper
        web.scrollView.refreshControl = refresher
        refresher.addTarget(self, action: #selector(pullToRefresh), for: .valueChanged)
        if #available(iOS 16.4, *) { web.isInspectable = true }
        view = web
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        if let url = pendingAppURL {
            pendingAppURL = nil
            handleAppURL(url)
        } else {
            route()
        }
    }

    @objc private func pullToRefresh() {
        if web.url == nil || web.url?.isFileURL == true {
            route()
        } else {
            web.reload()
        }
    }

    // MARK: - Navigasi

    /// Buka web app di laptop lewat /connect agar cookie akses selalu segar.
    private func route() {
        guard let server = Store.server, let code = Store.code else {
            showConnect(error: nil)
            return
        }
        var next = "/"
        if let source = pendingSource {
            next = "/#studio?source=" + Store.encode(source)
            pendingSource = nil
        }
        guard let url = URL(string: "\(server)/connect?code=\(Store.encode(code))&next=\(Store.encode(next))") else {
            showConnect(error: "Alamat laptop tidak valid.")
            return
        }
        web.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20))
    }

    private func showConnect(error: String?) {
        refresher.endRefreshing()
        guard let page = Bundle.main.url(forResource: "connect", withExtension: "html"),
              var parts = URLComponents(url: page, resolvingAgainstBaseURL: false) else { return }
        var items: [URLQueryItem] = []
        if let server = Store.server { items.append(URLQueryItem(name: "server", value: Store.display(server))) }
        if let code = Store.code { items.append(URLQueryItem(name: "code", value: code)) }
        if let error = error { items.append(URLQueryItem(name: "error", value: error)) }
        if pendingSource != nil { items.append(URLQueryItem(name: "pending", value: "1")) }
        parts.queryItems = items.isEmpty ? nil : items
        web.loadFileURL(parts.url ?? page, allowingReadAccessTo: page.deletingLastPathComponent())
    }

    /// clipagent://pair?server=…&code=… (dari QR/halaman laptop) atau clipagent://open?source=<link>.
    func handleAppURL(_ url: URL) {
        guard isViewLoaded else {
            pendingAppURL = url
            return
        }
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let value = { (name: String) in items.first(where: { $0.name == name })?.value }
        if let server = Store.normalize(value("server")), let code = value("code")?.trimmingCharacters(in: .whitespaces),
           !code.isEmpty {
            Store.save(server: server, code: code)
            toast("Terhubung ke \(Store.display(server))")
        }
        if let source = Store.findURL(value("source") ?? value("url") ?? value("text")) {
            pendingSource = source
        }
        route()
    }

    private func isExternal(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return false }
        guard let server = Store.server, let host = URL(string: server)?.host else { return true }
        return url.host?.lowercased() != host.lowercased()
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        guard let url = navigationAction.request.url, let scheme = url.scheme?.lowercased() else {
            decisionHandler(.allow)
            return
        }
        if scheme == "clipagent" {
            decisionHandler(.cancel)
            handleAppURL(url)
            return
        }
        if ["tel", "mailto", "sms", "itms-apps", "itms-services"].contains(scheme)
            || (navigationAction.navigationType == .linkActivated && isExternal(url)) {
            decisionHandler(.cancel)
            UIApplication.shared.open(url)                     // YouTube, GitHub, dsb. dibuka di luar aplikasi
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposition = http.value(forHTTPHeaderField: "Content-Disposition"),
           disposition.lowercased().contains("attachment") {
            decisionHandler(.download)
            return
        }
        decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        refresher.endRefreshing()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        loadFailed(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        loadFailed(error)
    }

    private func loadFailed(_ error: Error) {
        refresher.endRefreshing()
        let e = error as NSError
        if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled { return }
        if e.domain == "WebKitErrorDomain" && (e.code == 102 || e.code == 204) { return }   // jadi unduhan / media
        let where_ = Store.server.map { Store.display($0) } ?? "laptop"
        showConnect(error: "Tidak bisa terhubung ke \(where_). Pastikan Clip Agent berjalan di laptop, Akses dari HP "
                    + "menyala, dan iPhone memakai Wi-Fi yang sama. (\(e.localizedDescription))")
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webView.reload()
    }

    // MARK: - Pesan dari halaman

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let cmd = body["cmd"] as? String else { return }
        switch cmd {
        case "connect":
            guard let server = Store.normalize(body["server"] as? String) else {
                showConnect(error: "Alamat laptop tidak valid. Contoh: 192.168.1.10:8765")
                return
            }
            let code = (body["code"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !code.isEmpty else {
                showConnect(error: "Masukkan kode akses.")
                return
            }
            Store.save(server: server, code: code)
            route()
        case "changeServer":
            showConnect(error: nil)
        case "retry":
            route()
        case "scan":
            openScanner()
        case "copy":
            UIPasteboard.general.string = body["text"] as? String ?? ""
            handledPasteboardChange = UIPasteboard.general.changeCount
            toast("Disalin")
        default:
            break
        }
    }

    // MARK: - QR

    private func openScanner() {
        let present = { [weak self] in
            guard let self = self else { return }
            let scanner = QRScannerViewController()
            scanner.modalPresentationStyle = .fullScreen
            scanner.onResult = { [weak self] text in self?.handleScanned(text) }
            self.presentSafely(scanner)
        }
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            present()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { ok in
                DispatchQueue.main.async { ok ? present() : self.cameraDenied() }
            }
        default:
            cameraDenied()
        }
    }

    private func cameraDenied() {
        let alert = UIAlertController(title: "Izin kamera dimatikan",
                                      message: "Nyalakan kamera untuk Clip Agent di Pengaturan, atau ketik alamat dan kode akses.",
                                      preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "Pengaturan", style: .default) { _ in
            if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
        })
        alert.addAction(UIAlertAction(title: "Batal", style: .cancel))
        presentSafely(alert)
    }

    /// QR laptop berisi http://<ip>:<port>/connect?code=…; QR/link aplikasi berisi clipagent://pair?…
    private func handleScanned(_ text: String) {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            showConnect(error: "QR tidak dikenali.")
            return
        }
        if url.scheme?.lowercased() == "clipagent" {
            handleAppURL(url)
            return
        }
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), let host = parts.host,
              let code = parts.queryItems?.first(where: { $0.name == "code" })?.value, !code.isEmpty else {
            showConnect(error: "Ini bukan QR Akses dari HP Clip Agent. Buka tab Pengaturan di laptop.")
            return
        }
        let scheme = (parts.scheme ?? "http").lowercased()
        let server = "\(scheme)://\(host):\(parts.port ?? (scheme == "https" ? 443 : Store.defaultPort))"
        Store.save(server: server, code: code)
        toast("Terhubung ke \(Store.display(server))")
        route()
    }

    // MARK: - Unduhan → Foto

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("unduhan", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let name = suggestedFilename.isEmpty ? "clipagent.mp4" : suggestedFilename
        let dest = dir.appendingPathComponent(name)
        try? FileManager.default.removeItem(at: dest)
        downloads[download] = dest
        toast("Mengunduh \(name)…")
        completionHandler(dest)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: download) else { return }
        saveToPhotos(file)
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloads.removeValue(forKey: download)
        toast("Gagal mengunduh: \(error.localizedDescription)")
    }

    private func saveToPhotos(_ file: URL) {
        let ext = file.pathExtension.lowercased()
        let isVideo = ["mp4", "mov", "m4v"].contains(ext)
        let isImage = ["jpg", "jpeg", "png", "heic", "gif"].contains(ext)
        guard isVideo || isImage else {
            share(file)
            return
        }
        PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
            DispatchQueue.main.async {
                guard status == .authorized || status == .limited else {
                    self.toast("Izin Foto dimatikan; pilih tempat menyimpan.")
                    self.share(file)
                    return
                }
                PHPhotoLibrary.shared().performChanges({
                    if isVideo {
                        PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: file)
                    } else {
                        PHAssetChangeRequest.creationRequestForAssetFromImage(atFileURL: file)
                    }
                }, completionHandler: { ok, _ in
                    DispatchQueue.main.async {
                        if ok {
                            self.toast(isVideo ? "Video tersimpan di Foto" : "Gambar tersimpan di Foto")
                            try? FileManager.default.removeItem(at: file)
                        } else {
                            self.share(file)
                        }
                    }
                })
            }
        }
    }

    private func share(_ file: URL) {
        let sheet = UIActivityViewController(activityItems: [file], applicationActivities: nil)
        sheet.popoverPresentationController?.sourceView = view
        sheet.popoverPresentationController?.sourceRect = CGRect(x: view.bounds.midX, y: view.bounds.maxY - 40, width: 1, height: 1)
        presentSafely(sheet)
    }

    // MARK: - Dialog JavaScript (alert/confirm/prompt) dan jendela baru

    private func topController() -> UIViewController {
        var top: UIViewController = self
        while let next = top.presentedViewController, !next.isBeingDismissed { top = next }
        return top
    }

    private func presentSafely(_ controller: UIViewController, otherwise: (() -> Void)? = nil) {
        let top = topController()
        if top.isBeingPresented || top.isBeingDismissed || !isViewLoaded || view.window == nil {
            otherwise?()
            return
        }
        top.present(controller, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
        presentSafely(alert, otherwise: completionHandler)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "Batal", style: .cancel) { _ in completionHandler(false) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
        presentSafely(alert, otherwise: { completionHandler(false) })
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
        alert.addTextField { $0.text = defaultText }
        alert.addAction(UIAlertAction(title: "Batal", style: .cancel) { _ in completionHandler(nil) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(alert.textFields?.first?.text) })
        presentSafely(alert, otherwise: { completionHandler(nil) })
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {                 // target="_blank" / window.open
            if isExternal(url) {
                UIApplication.shared.open(url)
            } else {
                webView.load(navigationAction.request)
            }
        }
        return nil
    }

    // MARK: - Link dari clipboard (pengganti "Bagikan ke Clip Agent")

    /// Bila ada link di clipboard (mis. "Salin link" di YouTube), tampilkan tombol untuk membukanya di Studio.
    func checkPasteboard() {
        let board = UIPasteboard.general
        guard Store.server != nil, board.changeCount != handledPasteboardChange, board.hasStrings || board.hasURLs else { return }
        let change = board.changeCount
        board.detectPatterns(for: [.probableWebURL]) { [weak self] result in
            DispatchQueue.main.async {
                guard let self = self, case .success(let found) = result, found.contains(.probableWebURL),
                      UIPasteboard.general.changeCount == change else { return }
                self.showBanner(change: change)
            }
        }
    }

    private func showBanner(change: Int) {
        banner?.removeFromSuperview()
        let box = UIView()
        box.translatesAutoresizingMaskIntoConstraints = false
        box.backgroundColor = .secondarySystemBackground
        box.layer.cornerRadius = 16
        box.layer.shadowColor = UIColor.black.cgColor
        box.layer.shadowOpacity = 0.18
        box.layer.shadowRadius = 12
        box.layer.shadowOffset = CGSize(width: 0, height: 4)

        let open = UIButton(type: .system)
        open.setTitle("Buka link yang disalin di Studio", for: .normal)
        open.titleLabel?.font = .preferredFont(forTextStyle: .headline)
        open.titleLabel?.adjustsFontForContentSizeCategory = true
        open.tintColor = .white
        open.backgroundColor = Self.violet
        open.layer.cornerRadius = 12
        open.addAction(UIAction { [weak self] _ in self?.useClipboard(change: change) }, for: .touchUpInside)

        let close = UIButton(type: .system)
        close.setImage(UIImage(systemName: "xmark"), for: .normal)
        close.accessibilityLabel = "Tutup"
        close.tintColor = .label
        close.addAction(UIAction { [weak self] _ in
            self?.handledPasteboardChange = change
            self?.hideBanner()
        }, for: .touchUpInside)

        let row = UIStackView(arrangedSubviews: [open, close])
        row.translatesAutoresizingMaskIntoConstraints = false
        row.spacing = 8
        row.alignment = .center
        box.addSubview(row)
        view.addSubview(box)
        NSLayoutConstraint.activate([
            box.leadingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.leadingAnchor, constant: 12),
            box.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -12),
            box.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -12),
            row.leadingAnchor.constraint(equalTo: box.leadingAnchor, constant: 10),
            row.trailingAnchor.constraint(equalTo: box.trailingAnchor, constant: -6),
            row.topAnchor.constraint(equalTo: box.topAnchor, constant: 10),
            row.bottomAnchor.constraint(equalTo: box.bottomAnchor, constant: -10),
            open.heightAnchor.constraint(greaterThanOrEqualToConstant: 48),
            close.widthAnchor.constraint(equalToConstant: 44),
            close.heightAnchor.constraint(equalToConstant: 44),
        ])
        banner = box
        box.alpha = 0
        UIView.animate(withDuration: 0.2) { box.alpha = 1 }
    }

    private func hideBanner() {
        guard let box = banner else { return }
        banner = nil
        UIView.animate(withDuration: 0.2, animations: { box.alpha = 0 }, completion: { _ in box.removeFromSuperview() })
    }

    private func useClipboard(change: Int) {
        handledPasteboardChange = change
        hideBanner()
        let board = UIPasteboard.general                                  // iOS bisa bertanya "Izinkan Tempel?"
        guard let source = Store.findURL(board.url?.absoluteString ?? board.string) else {
            toast("Tidak ada link di clipboard.")
            return
        }
        pendingSource = source
        route()
    }

    // MARK: - Toast

    private func toast(_ text: String) {
        toastLabel?.removeFromSuperview()
        let label = PaddedLabel()
        label.translatesAutoresizingMaskIntoConstraints = false
        label.text = text
        label.numberOfLines = 0
        label.textAlignment = .center
        label.font = .preferredFont(forTextStyle: .subheadline)
        label.textColor = .white
        label.backgroundColor = UIColor.black.withAlphaComponent(0.8)
        label.layer.cornerRadius = 12
        label.layer.masksToBounds = true
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            label.leadingAnchor.constraint(greaterThanOrEqualTo: view.safeAreaLayoutGuide.leadingAnchor, constant: 24),
            label.trailingAnchor.constraint(lessThanOrEqualTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -24),
            label.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -90),
        ])
        toastLabel = label
        UIAccessibility.post(notification: .announcement, argument: text)
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.6) { [weak label] in
            UIView.animate(withDuration: 0.25, animations: { label?.alpha = 0 }, completion: { _ in label?.removeFromSuperview() })
        }
    }
}

/// Label dengan ruang di sekitar teks (untuk toast).
private final class PaddedLabel: UILabel {
    private let inset = UIEdgeInsets(top: 10, left: 16, bottom: 10, right: 16)
    override func drawText(in rect: CGRect) { super.drawText(in: rect.inset(by: inset)) }
    override var intrinsicContentSize: CGSize {
        let size = super.intrinsicContentSize
        return CGSize(width: size.width + inset.left + inset.right, height: size.height + inset.top + inset.bottom)
    }
    override func textRect(forBounds bounds: CGRect, limitedToNumberOfLines numberOfLines: Int) -> CGRect {
        let rect = super.textRect(forBounds: bounds.inset(by: inset), limitedToNumberOfLines: numberOfLines)
        return rect.inset(by: UIEdgeInsets(top: -inset.top, left: -inset.left, bottom: -inset.bottom, right: -inset.right))
    }
}

/// Mencegah siklus referensi antara WKUserContentController dan layar.
private final class WeakScriptHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

import Foundation

/// Alamat laptop dan kode akses yang tersimpan, plus pembantu untuk alamat dan link.
enum Store {
    static let defaultPort = 8765
    private static let defaults = UserDefaults.standard

    static var server: String? { defaults.string(forKey: "server") }
    static var code: String? { defaults.string(forKey: "code") }

    static func save(server: String, code: String) {
        defaults.set(server, forKey: "server")
        defaults.set(code, forKey: "code")
    }

    /// "192.168.1.10:8765" atau "192.168.1.10" → "http://192.168.1.10:8765". Nil bila bukan alamat.
    static func normalize(_ raw: String?) -> String? {
        guard var text = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
        let lower = text.lowercased()
        if !lower.hasPrefix("http://") && !lower.hasPrefix("https://") {
            text = "http://" + text
        }
        guard let parts = URLComponents(string: text), let host = parts.host, !host.isEmpty else { return nil }
        let scheme = (parts.scheme ?? "http").lowercased()
        let port = parts.port ?? (scheme == "https" ? 443 : defaultPort)
        return "\(scheme)://\(host):\(port)"
    }

    static func display(_ server: String) -> String {
        server.replacingOccurrences(of: "https://", with: "").replacingOccurrences(of: "http://", with: "")
    }

    /// Link pertama di teks (mis. teks "Bagikan" dari YouTube).
    static func findURL(_ text: String?) -> String? {
        guard let text = text, !text.isEmpty,
              let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue) else { return nil }
        let match = detector.firstMatch(in: text, options: [], range: NSRange(text.startIndex..., in: text))
        guard let url = match?.url, let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return nil }
        return url.absoluteString
    }

    /// Persen-encode penuh (seperti Uri.encode di Android), aman untuk nilai query.
    static func encode(_ value: String) -> String {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
    }
}

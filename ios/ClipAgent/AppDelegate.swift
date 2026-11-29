import UIKit

/// Clip Agent untuk iPhone: remote untuk Clip Agent yang berjalan di laptop (Wi-Fi yang sama).
/// Unduhan YouTube, AI, dan render tetap di laptop; iPhone dipakai untuk membuat klip, memantau, dan menyimpan hasil.
@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        true
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private let main = WebViewController()

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        if let url = connectionOptions.urlContexts.first?.url {
            main.pendingAppURL = url            // dibuka lewat clipagent://… saat aplikasi belum berjalan
        }
        let window = UIWindow(windowScene: windowScene)
        window.rootViewController = main
        window.makeKeyAndVisible()
        self.window = window
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        if let url = URLContexts.first?.url {
            main.handleAppURL(url)
        }
    }

    func sceneDidBecomeActive(_ scene: UIScene) {
        main.checkPasteboard()
    }
}

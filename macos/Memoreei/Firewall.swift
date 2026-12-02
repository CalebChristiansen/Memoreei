import AppKit

/// macOS's application firewall, which asks "accept incoming connections?" the first time
/// the server listens beyond this Mac. Every new build is a new identity to it (ad-hoc
/// signing), so it asks again after each update. The app says so first, once per build.
enum Firewall {
    private static let tool = "/usr/libexec/ApplicationFirewall/socketfilterfw"
    private static let introducedKey = "firewallIntroducedFor"
    /// This copy of this build: the firewall tells apps apart by path and signature.
    private static var build: String { "\(AppInfo.version) \(Bundle.main.bundlePath)" }

    /// Whether listening on MEMOREEI_HOST will make the firewall ask: it's on, isn't
    /// blocking everything (it doesn't ask then), and has no answer for this server yet.
    static var willAsk: Bool {
        if ["127.0.0.1", "localhost", "::1"].contains(Settings.host) { return false }
        guard let state = query("--getglobalstate"), state.contains("enabled") else { return false }
        if query("--getblockall")?.contains("ENABLED") == true { return false }
        // Unreadable: assume it asks, since saying so needlessly costs one click.
        guard let entry = query("--getappblocked", Paths.serverApp.path) else { return true }
        return entry.contains("not part of the firewall")
    }

    /// Whether the user still needs telling: the firewall will ask, and this build hasn't
    /// said so yet.
    static var needsIntroducing: Bool {
        UserDefaults.standard.string(forKey: introducedKey) != build && willAsk
    }

    /// Say what macOS is about to ask and what to answer, before it does.
    static func introduce() {
        UserDefaults.standard.set(build, forKey: introducedKey)
        Log.app("telling the user the firewall will ask")
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "macOS will ask about incoming connections"
        a.informativeText = "Next, it asks whether \u{201C}Memoreei Server\u{201D} may accept incoming " +
            "network connections. Click Allow so your other devices and agents can reach Memoreei. " +
            "This Mac and Memoreei Cloud work either way."
        a.addButton(withTitle: "Continue")
        a.runModal()
    }

    private static func query(_ args: String...) -> String? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: tool)
        p.arguments = args
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return nil }
        let text = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)
        p.waitUntilExit()
        return p.terminationStatus == 0 ? text : nil
    }
}

import AppKit
import Security

/// macOS's application firewall, which asks "accept incoming connections?" the first time
/// the server listens beyond this Mac. It keeps each answer against the server's bundle ID
/// and code hash, and with ad-hoc signing every update brings a new hash (the version is
/// in the server's Info.plist, which the hash covers), so it asks again after each one.
/// The app says so first, once per server hash.
enum Firewall {
    private static let tool = "/usr/libexec/ApplicationFirewall/socketfilterfw"
    private static let introducedKey = "firewallIntroducedFor"

    /// The server's code hash: what the firewall's answer is kept against.
    private static var server: String {
        var code: SecStaticCode?
        var info: CFDictionary?
        guard SecStaticCodeCreateWithPath(Paths.serverApp as CFURL, [], &code) == errSecSuccess,
              let code = code,
              SecCodeCopySigningInformation(code, [], &info) == errSecSuccess,
              let hash = (info as? [String: Any])?[kSecCodeInfoUnique as String] as? Data
        else { return "\(AppInfo.version) \(Paths.serverApp.path)" }
        return hash.map { String(format: "%02x", $0) }.joined()
    }

    /// Whether listening on MEMOREEI_HOST will make the firewall ask: it's on, isn't
    /// blocking everything (it doesn't ask then), and has no answer for this server yet.
    static var willAsk: Bool {
        if ["127.0.0.1", "localhost", "::1"].contains(Settings.host) { return false }
        guard let state = query("--getglobalstate"), state.contains("enabled") else { return false }
        if query("--getblockall")?.contains("ENABLED") == true { return false }
        // An ad-hoc server always reads "not part of the firewall" here, answered or not
        // (the answer is kept by hash, this looks by path); a signed one would read
        // "permitted" or "blocked" once answered. Unreadable: assume it asks.
        guard let entry = query("--getappblocked", Paths.serverApp.path) else { return true }
        return entry.contains("not part of the firewall")
    }

    /// Whether the user still needs telling: the firewall will ask, and hasn't been
    /// introduced for this server yet.
    static var needsIntroducing: Bool {
        UserDefaults.standard.string(forKey: introducedKey) != server && willAsk
    }

    /// Say what macOS is about to ask and what to answer, before it does.
    static func introduce() {
        UserDefaults.standard.set(server, forKey: introducedKey)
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

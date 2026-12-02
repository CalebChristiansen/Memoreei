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

    /// The user has been told, for this server.
    static func markIntroduced() {
        UserDefaults.standard.set(server, forKey: introducedKey)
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

/// What macOS is about to ask and what to answer, before it does; then, once the user has
/// read it, the same window waits with them for macOS's question and closes when it's
/// answered. Not modal: the server goes on serving this Mac meanwhile.
final class FirewallWindow: NSWindowController, NSWindowDelegate {
    private let onContinue: () -> Void
    private let onDone: () -> Void
    private var continued = false
    private var sawPrompt = false
    private var finished = false
    private var observers: [NSObjectProtocol] = []
    private var giveUp: Timer?
    private let statusLabel = NSTextField(labelWithString: "")
    private let waitingDots = TypingDots()
    private let continueButton = NSButton(title: "Continue", target: nil, action: nil)
    /// Whose window macOS's "accept incoming connections?" is.
    private static let prompter = "com.apple.UserNotificationCenter"

    /// onContinue: let the server listen where it's configured to. onDone: the window has gone.
    init(onContinue: @escaping () -> Void, onDone: @escaping () -> Void) {
        self.onContinue = onContinue
        self.onDone = onDone
        let window = NSWindow(
            contentRect: NSRect(origin: .zero, size: Brand.setupWindowSize),
            styleMask: [.titled, .closable], backing: .buffered, defer: false)
        window.title = "Welcome to Memoreei"
        window.backgroundColor = Brand.surface
        super.init(window: window)
        window.delegate = self
        window.isReleasedWhenClosed = false
        build()
        window.center()
    }

    required init?(coder: NSCoder) { fatalError() }

    private func build() {
        let title = NSTextField(labelWithString: "Let your agents reach Memoreei")
        title.font = .systemFont(ofSize: 24, weight: .bold)

        // What macOS's question will look like, and the button to click.
        let ask = NSTextField(labelWithString: "macOS asks next. Click")
        ask.font = .systemFont(ofSize: 17)
        let allow = PictureButton(title: "Allow")
        let row = NSStackView(views: [Picture.network(), ask, allow])
        row.alignment = .centerY
        row.spacing = 14
        let aside = NSTextField(labelWithString: "Memoreei Cloud works either way.")
        aside.font = .systemFont(ofSize: 13)
        aside.textColor = .secondaryLabelColor

        continueButton.target = self
        continueButton.action = #selector(continueClicked)
        continueButton.bezelStyle = .rounded
        continueButton.bezelColor = Brand.teal
        continueButton.keyEquivalent = "\r"
        statusLabel.font = .systemFont(ofSize: 13)
        statusLabel.textColor = .secondaryLabelColor
        waitingDots.isHidden = true
        let footer = NSStackView(views: [waitingDots, statusLabel, NSView(), continueButton])
        footer.spacing = 8

        let stack = NSStackView(views: [title, row, aside, footer])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.distribution = .equalSpacing
        stack.edgeInsets = NSEdgeInsets(top: 18, left: 32, bottom: 22, right: 32)
        stack.translatesAutoresizingMaskIntoConstraints = false
        let content = window!.contentView!
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            row.centerXAnchor.constraint(equalTo: stack.centerXAnchor),
            aside.centerXAnchor.constraint(equalTo: stack.centerXAnchor),
            footer.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -64),
        ])
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    @objc private func continueClicked() { proceed() }

    /// Told, so the server may listen beyond this Mac now, and macOS ask about it.
    private func proceed() {
        guard !continued else { return }
        continued = true
        Firewall.markIntroduced()
        Log.app("told the user the firewall will ask; waiting for it")
        continueButton.isHidden = true
        continueButton.keyEquivalent = ""
        waitingDots.isHidden = false
        statusLabel.stringValue = "Waiting for macOS to ask\u{2026}"
        watch()
        onContinue()
    }

    /// macOS's question is UserNotificationCenter's: it comes to the front to ask, and
    /// steps aside once answered.
    private func watch() {
        let center = NSWorkspace.shared.notificationCenter
        let isPrompter: (Notification) -> Bool = { note in
            (note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)?
                .bundleIdentifier == FirewallWindow.prompter
        }
        observers.append(center.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] note in
            guard let self = self, isPrompter(note) else { return }
            self.sawPrompt = true
            self.giveUp?.invalidate()
            self.statusLabel.stringValue = "Waiting for your answer\u{2026}"
        })
        for name in [NSWorkspace.didDeactivateApplicationNotification,
                     NSWorkspace.didTerminateApplicationNotification] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] note in
                guard let self = self, self.sawPrompt, isPrompter(note) else { return }
                Log.app("macOS's firewall question was answered")
                self.finish()
            })
        }
    }

    /// The server is listening where it's configured to. macOS asks as it starts to, so if
    /// it hasn't within a while it already had an answer, and there's nothing to wait for.
    func serverListening() {
        guard continued, !sawPrompt, giveUp == nil else { return }
        giveUp = Timer.scheduledTimer(withTimeInterval: 15, repeats: false) { [weak self] _ in
            Log.app("macOS's firewall didn't ask")
            self?.finish()
        }
    }

    private func finish() {
        guard !finished else { return }
        finished = true
        giveUp?.invalidate()
        observers.forEach { NSWorkspace.shared.notificationCenter.removeObserver($0) }
        observers = []
        window?.delegate = nil
        window?.close()
        onDone()
    }

    /// Closed by hand: as good as Continue, and nothing left to wait for.
    func windowWillClose(_ notification: Notification) {
        proceed()
        finish()
    }
}

/// A picture of a button: looks like one, does nothing.
final class PictureButton: NSButton {
    convenience init(title: String) {
        self.init(frame: .zero)
        self.title = title
        bezelStyle = .rounded
        controlSize = .large
        refusesFirstResponder = true
    }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }
}

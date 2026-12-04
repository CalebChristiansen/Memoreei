import AppKit

/// Memoreei in the menu bar. The server runs as long as the app does: quitting one stops
/// the other, and "Start at login" brings both back.
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let server = Server()
    private let updates = Updates()
    private var statusItem: NSStatusItem!
    private var onboarding: OnboardingWindow?
    private var firewallWindow: FirewallWindow?
    private var openWhenReady = false

    private let statusLine = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    private let accessNote = NSMenuItem(title: "Can't read Messages yet", action: nil, keyEquivalent: "")
    private let accessItem = NSMenuItem(title: "Allow Access to Messages…", action: #selector(showOnboarding), keyEquivalent: "")
    private let openItem = NSMenuItem(title: "Open Dashboard", action: #selector(openDashboard), keyEquivalent: "o")
    private let connectionsItem = NSMenuItem(title: "Connections…", action: #selector(openConnections), keyEquivalent: "")
    private let retryItem = NSMenuItem(title: "Start Server", action: #selector(retry), keyEquivalent: "")
    private let loginItem = NSMenuItem(title: "Start at Login", action: #selector(toggleLogin), keyEquivalent: "")
    private let logItem = NSMenuItem(title: "Show Log", action: #selector(showLog), keyEquivalent: "")
    private let updateItem = NSMenuItem(title: "Update…", action: #selector(openUpdate), keyEquivalent: "")
    private let aboutItem = NSMenuItem(title: "About Memoreei", action: #selector(about), keyEquivalent: "")
    private let quitItem = NSMenuItem(title: "Quit Memoreei", action: #selector(quit), keyEquivalent: "q")

    func applicationDidFinishLaunching(_ notification: Notification) {
        Paths.ensureDirectories()
        guard claimInstance() else { return }

        buildMenu()
        server.onChange = { [weak self] _ in self?.serverChanged() }
        server.onAskedToQuit = {
            Log.app("quit from the dashboard")
            exit(0)  // a clean exit: launchd leaves it quit
        }
        updates.onChange = { [weak self] in self?.refreshMenu() }
        DistributedNotificationCenter.default().addObserver(
            self, selector: #selector(otherCopyAskedToShow), name: Signals.show, object: nil,
            suspensionBehavior: .deliverImmediately)

        // Opened by hand (not by launchd at login): the user wants to see something.
        if !LaunchAgent.launchedByLaunchd { openWhenReady = true }
        if FileManager.default.fileExists(atPath: Signals.openOnStart.path) {
            try? FileManager.default.removeItem(at: Signals.openOnStart)
            openWhenReady = true
        }

        Log.app("Memoreei \(AppInfo.version) starting\(LaunchAgent.launchedByLaunchd ? " (launchd)" : "")")
        // One question at a time: Full Disk Access, then a word about the firewall, then
        // macOS's "accept incoming connections?". Until the first two are done with, the
        // server listens on this Mac only, which the firewall doesn't ask about. Every new
        // build is a new identity to both, so this is every first start after an update.
        let needsAccess = DiskAccess.check() == .missing
        let needsIntroducing = !needsAccess && Firewall.needsIntroducing
        // Granted, then quit by macOS's "Quit & Reopen" before setup could finish: this
        // copy, reopened, finishes it.
        let justGranted = !needsAccess && UserDefaults.standard.bool(forKey: Self.accessJustGranted)
        server.loopbackOnly = needsAccess || needsIntroducing
        server.start()
        updates.start()
        if needsAccess {
            openWhenReady = false
            showOnboarding()
        } else if justGranted {
            Log.app("reopened after the Full Disk Access grant; finishing setup")
            DispatchQueue.main.async { [weak self] in self?.afterAccess(granted: true) }
        } else if needsIntroducing {
            DispatchQueue.main.async { [weak self] in self?.finishSetup() }
        }
    }

    /// One copy runs at a time. A second copy opened by hand wakes the first and leaves;
    /// a hand-opened copy with Start at Login on hands over to launchd's copy, so the
    /// running server is always the one launchd restarts after a crash.
    private func claimInstance() -> Bool {
        // Straight off the disk image, or from the read-only copy macOS runs a downloaded
        // app from until it's moved: Start at Login would point at a path that goes away.
        if !LaunchAgent.launchedByLaunchd && Paths.bundleIsReadOnly {
            Log.app("running from a read-only volume (\(Bundle.main.bundlePath)); asking to be moved")
            NSApp.activate(ignoringOtherApps: true)
            let a = NSAlert()
            a.messageText = "Move Memoreei to Applications"
            a.informativeText = "It can\u{2019}t run from the disk image. Drag it into Applications, " +
                "then open it from there."
            a.addButton(withTitle: "Show in Finder")
            a.addButton(withTitle: "Quit")
            if a.runModal() == .alertFirstButtonReturn {
                // Side by side: this copy (in the disk image's window) and where it goes.
                NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL])
                NSWorkspace.shared.open(URL(fileURLWithPath: "/Applications"))
            }
            exit(0)
        }
        if LaunchAgent.launchedByLaunchd {
            if InstanceLock.acquire(waiting: 15) { return true }
            Log.app("another copy is running; launchd's copy is leaving")
            exit(0)
        }
        if !InstanceLock.tryAcquire() {
            Signals.postShow()
            exit(0)
        }
        if LaunchAgent.isInstalled {
            // The agent starts another copy (this one was moved, or is a newer one kept
            // somewhere else): the copy that was opened is the one that runs from now on.
            if !LaunchAgent.startsThisCopy {
                do {
                    try LaunchAgent.repoint()
                    Log.app("Start at Login now starts \(Bundle.main.bundlePath)")
                } catch {
                    Log.app("couldn't point Start at Login here (\(error)); running without it")
                    return true
                }
            }
            FileManager.default.createFile(atPath: Signals.openOnStart.path, contents: nil)
            LaunchAgent.handOver()
            exit(0)
        }
        return true
    }

    // MARK: - Menu

    private func buildMenu() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.toolTip = "Memoreei"
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false
        statusLine.isEnabled = false
        accessNote.isEnabled = false
        accessNote.indentationLevel = 1
        accessNote.attributedTitle = NSAttributedString(string: accessNote.title, attributes: [
            .font: NSFont.menuFont(ofSize: NSFont.smallSystemFontSize),
            .foregroundColor: NSColor.secondaryLabelColor,
        ])
        accessItem.image = Brand.dot(Brand.amber)
        updateItem.image = Brand.dot(Brand.amber)
        for item in [accessItem, openItem, connectionsItem, retryItem, loginItem, logItem, updateItem, aboutItem, quitItem] {
            item.target = self
        }
        for item in [statusLine, accessNote, retryItem, .separator(), accessItem, openItem, connectionsItem, updateItem,
                     .separator(), loginItem, logItem, .separator(), aboutItem, quitItem] {
            menu.addItem(item)
        }
        statusItem.menu = menu
        refreshMenu()
    }

    func menuWillOpen(_ menu: NSMenu) { refreshMenu() }

    private func refreshMenu() {
        switch server.state {
        case .starting: statusLine.title = "Starting…"
        case .running: statusLine.title = "Running on port \(server.port)"
        case .portInUse: statusLine.title = "Port \(server.port) is taken"
        case .stopped(let reason): statusLine.title = reason
        }
        statusLine.image = Brand.dot(server.state == .running ? Brand.teal : NSColor.tertiaryLabelColor)
        openItem.isEnabled = server.state == .running
        connectionsItem.isEnabled = server.state == .running
        retryItem.isHidden = server.state == .running || server.state == .starting
        let needsAccess = DiskAccess.check() == .missing
        accessItem.isHidden = !needsAccess
        accessNote.isHidden = !needsAccess
        loginItem.state = LaunchAgent.isInstalled ? .on : .off
        if let release = updates.available {
            updateItem.title = "Update to \(release.version)…"
            updateItem.isHidden = false
        } else {
            updateItem.isHidden = true
        }
        statusItem.button?.image = Brand.menuBarImage(attention: needsAccess)
    }

    private func serverChanged() {
        refreshMenu()
        switch server.state {
        case .running:
            if !server.loopbackOnly { firewallWindow?.serverListening() }
            openIfWaiting()
        case .portInUse(let holder):
            alert("Port \(server.port) is taken",
                  "\(holder.prefix(1).uppercased() + holder.dropFirst()) is using it. " +
                  "Quit that, then choose Start Server in the Memoreei menu.")
        default:
            break
        }
    }

    // MARK: - Actions

    @objc private func openDashboard() { openPage(nil) }

    /// Claude.ai, ChatGPT and agents: Memoreei Cloud, your own address, every chatbot and key.
    @objc private func openConnections() { openPage("connections") }

    private func openPage(_ page: String?) {
        guard server.state == .running else {
            openWhenReady = true
            return
        }
        Server.runCLI(["admin-url"] + (page.map { ["--page", $0] } ?? [])) { [weak self] url in
            guard let link = url.flatMap(URL.init(string:)) else {
                self?.alert("Couldn't open the dashboard", "See the log for what went wrong.")
                return
            }
            NSWorkspace.shared.open(link)
        }
    }

    /// The dashboard, if it was asked for, once setup is out of the way and the server is
    /// on its final address (not on loopback for setup: it's about to restart).
    private func openIfWaiting() {
        guard openWhenReady, onboarding == nil, firewallWindow == nil, !server.loopbackOnly,
              server.state == .running else { return }
        openWhenReady = false
        openDashboard()
    }

    @objc private func otherCopyAskedToShow() {
        if let window = firewallWindow { window.show(); return }
        if DiskAccess.check() == .missing { showOnboarding() } else { openDashboard() }
    }

    @objc private func showOnboarding() {
        if let existing = onboarding { existing.show(); return }
        let window = OnboardingWindow { [weak self] granted in
            guard let self = self else { return }
            self.onboarding = nil
            // Closed because the app is quitting (macOS's "Quit & Reopen"): the reopened
            // copy carries on from here, so leave its marker be.
            guard !self.quitting else { return }
            Log.app("setup window done (\(granted ? "access granted" : "without access"))")
            self.refreshMenu()
            self.afterAccess(granted: granted)
        }
        onboarding = window
        window.show()
    }

    /// Set by the setup window the moment access lands, cleared once finishOnboarding runs:
    /// if it's still set at the next start, macOS quit this app in between.
    static let accessJustGranted = "accessJustGranted"
    private var quitting = false

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting = true
        return .terminateNow
    }

    /// The Full Disk Access step is over, granted or skipped. A grant turns Start at Login
    /// on by default, which hands over to launchd's copy: that copy starts afresh and does
    /// the rest (the firewall included). Otherwise the rest happens here.
    private func afterAccess(granted: Bool) {
        if granted && handsOverAfterGrant {
            finishOnboarding()
            return
        }
        finishSetup { [weak self] in if granted { self?.finishOnboarding() } }
    }

    /// Setup's last step. While the server is held on loopback and the firewall is going
    /// to ask about it, say so, and wait with the user for the question; then (or straight
    /// away) the server listens where it's configured to.
    private func finishSetup(then done: @escaping () -> Void = {}) {
        if let window = firewallWindow { window.show(); return }
        guard server.loopbackOnly, Firewall.needsIntroducing else {
            server.listenAsConfigured()
            done()
            openIfWaiting()
            return
        }
        let window = FirewallWindow(
            onContinue: { [weak self] in self?.server.listenAsConfigured() },
            onDone: { [weak self] in
                self?.firewallWindow = nil
                done()
                self?.openIfWaiting()
            })
        firewallWindow = window
        window.show()
    }

    private static let startAtLoginDecided = "startAtLoginDecided"

    /// Whether finishOnboarding will turn Start at Login on, and so hand over to launchd.
    private var handsOverAfterGrant: Bool {
        !UserDefaults.standard.bool(forKey: Self.startAtLoginDecided)
            && !LaunchAgent.isInstalled && !LaunchAgent.launchedByLaunchd
    }

    /// After the grant: Start at Login goes on by default (handing over to launchd, whose
    /// copy opens the dashboard), unless the user has already chosen.
    private func finishOnboarding() {
        UserDefaults.standard.removeObject(forKey: Self.accessJustGranted)
        if !UserDefaults.standard.bool(forKey: Self.startAtLoginDecided) {
            UserDefaults.standard.set(true, forKey: Self.startAtLoginDecided)
            if !LaunchAgent.isInstalled {
                enableStartAtLogin(openDashboardAfter: true)
                return
            }
        }
        askForDashboard()
    }

    /// Setup's way to open the dashboard: through openWhenReady, so it opens once however
    /// many paths ask (the end of setup, and the note a hand-opened copy left at start),
    /// and only once the server is up on its final address.
    private func askForDashboard() {
        openWhenReady = true
        openIfWaiting()
    }

    @objc private func toggleLogin() {
        UserDefaults.standard.set(true, forKey: Self.startAtLoginDecided)
        if LaunchAgent.isInstalled {
            LaunchAgent.remove()
            refreshMenu()
        } else {
            enableStartAtLogin(openDashboardAfter: false)
        }
    }

    private func enableStartAtLogin(openDashboardAfter: Bool) {
        do {
            try LaunchAgent.write()
        } catch {
            alert("Couldn't turn on Start at Login", error.localizedDescription)
            finishSetup()  // no hand-over after all (see afterAccess)
            return
        }
        refreshMenu()
        // Already launchd's: the file is all that was missing. Otherwise hand over, so
        // launchd's copy (restarted if it ever crashes) is the one serving from now on.
        if LaunchAgent.launchedByLaunchd {
            if openDashboardAfter { askForDashboard() }
            return
        }
        if openDashboardAfter {
            FileManager.default.createFile(atPath: Signals.openOnStart.path, contents: nil)
        }
        server.stop()
        LaunchAgent.handOver()
        exit(0)
    }

    @objc private func retry() { server.restart() }

    @objc private func showLog() {
        NSWorkspace.shared.open(Paths.serverLog)
    }

    @objc private func openUpdate() {
        if let page = updates.available?.page { NSWorkspace.shared.open(page) }
    }

    @objc private func about() {
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationVersion: AppInfo.version,
            .version: "",
        ])
    }

    @objc private func quit() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "Quit Memoreei?"
        a.informativeText = "Apps searching your memoreeis lose access until you open it again."
        a.addButton(withTitle: "Quit")
        a.addButton(withTitle: "Cancel")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        server.stop()
        Log.app("quit")
        exit(0)  // a clean exit: launchd leaves it quit
    }

    private func alert(_ title: String, _ text: String) {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        a.runModal()
    }

    func applicationWillTerminate(_ notification: Notification) {
        server.stop()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
signal(SIGTERM, SIG_IGN)
let sigterm = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
sigterm.setEventHandler { NSApp.terminate(nil) }
sigterm.resume()
app.run()

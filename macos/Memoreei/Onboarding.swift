import AppKit

/// Full Disk Access, as this app sees it. The server is this app's child, so they share
/// one answer: the grant belongs to Memoreei.app.
enum DiskAccess {
    enum Status { case granted, missing, noMessages }

    static func check() -> Status {
        let fd = open(Paths.messagesDB.path, O_RDONLY)
        if fd >= 0 { close(fd); return .granted }
        // Without access even the folder is hidden, so a missing file reads as EPERM.
        return errno == ENOENT ? .noMessages : .missing
    }

    static let paneURL = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles")!
}

/// The first-run window: how to give Memoreei Full Disk Access, which no app can ask
/// for. It watches for the grant and moves on by itself once it lands.
final class OnboardingWindow: NSWindowController, NSWindowDelegate {
    private var timer: Timer?
    private var promptObserver: NSObjectProtocol?
    private let statusLabel = NSTextField(labelWithString: "")
    private let waitingDots = TypingDots()
    private let openButton = NSButton(title: "", target: nil, action: nil)
    private let continueButton = NSButton(title: "Continue", target: nil, action: nil)
    private let laterButton = NSButton(title: "Not Now", target: nil, action: nil)
    private let onDone: (_ granted: Bool) -> Void

    init(onDone: @escaping (_ granted: Bool) -> Void) {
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

    /// Pictures of what the user will see and click, in order, a word or two each.
    private func build() {
        let settings = AppInfo.settingsName
        let title = NSTextField(labelWithString: "Let Memoreei read your Messages")
        title.font = .systemFont(ofSize: 24, weight: .bold)

        // Numbered, each a picture of the thing and a few words. System Preferences (up
        // to macOS 12) has a lock and checkboxes; System Settings (13 on) asks for the
        // password itself and has switches.
        let icon = DraggableAppIcon()
        let dragBox = DashedBox(views: [icon])
        var steps: [(NSView, String)] = []
        if settings == "System Preferences" { steps.append((Picture.lock(), "Unlock \(settings)")) }
        steps.append((dragBox, "Drag Memoreei into the list"))
        steps.append(settings == "System Preferences"
            ? (Picture.checkbox(), "Tick the Memoreei box") : (Picture.switchOn(), "Switch Memoreei on"))
        let row = NSStackView(views: steps.enumerated().map { tile($0.element.0, $0.offset + 1, $0.element.1) })
        row.alignment = .top
        row.distribution = .fillEqually
        row.spacing = 16

        let note = Panel(text: {
            let text = NSMutableAttributedString(string: "Then, if macOS asks: ", attributes: small)
            text.append(NSAttributedString(string: "Quit & Reopen", attributes: smallBold))
            return text
        }())

        openButton.title = "Open \(settings)"
        openButton.target = self
        openButton.action = #selector(openSettings)
        openButton.bezelStyle = .rounded
        openButton.bezelColor = Brand.teal
        openButton.keyEquivalent = "\r"
        laterButton.target = self
        laterButton.action = #selector(notNow)
        laterButton.bezelStyle = .rounded
        continueButton.target = self
        continueButton.action = #selector(finish)
        continueButton.bezelStyle = .rounded
        continueButton.bezelColor = Brand.teal
        continueButton.isHidden = true

        statusLabel.font = .systemFont(ofSize: 13)
        let footer = NSStackView(views: [waitingDots, statusLabel, NSView(), laterButton, openButton, continueButton])
        footer.spacing = 8
        footer.setCustomSpacing(12, after: laterButton)

        let stack = NSStackView(views: [title, row, note, footer])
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
            row.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -64),
            note.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -64),
            footer.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -64),
            dragBox.widthAnchor.constraint(equalToConstant: 112),
            icon.widthAnchor.constraint(equalToConstant: 88),
            icon.heightAnchor.constraint(equalToConstant: 88),
        ])
        waiting()
    }

    private let small: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
    private let smallBold: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13, weight: .bold), .foregroundColor: NSColor.labelColor]

    /// A step: what it looks like, then its number and a few words.
    private func tile(_ picture: NSView, _ n: Int, _ text: String) -> NSView {
        let label = NSTextField(wrappingLabelWithString: text)
        label.font = .systemFont(ofSize: 14)
        label.preferredMaxLayoutWidth = 150
        let words = NSStackView(views: [NumberBadge(n), label])
        words.alignment = .top
        words.spacing = 8
        let frame = NSStackView(views: [picture])  // one height for every picture
        frame.heightAnchor.constraint(equalToConstant: 120).isActive = true
        let tile = NSStackView(views: [frame, words])
        tile.orientation = .vertical
        tile.alignment = .centerX
        tile.spacing = 10
        return tile
    }

    private func waiting() {
        statusLabel.stringValue = "Waiting for access…"
        statusLabel.textColor = .secondaryLabelColor
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
        watchForSystemPrompts()
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
            self?.poll()
        }
        poll()
    }

    private func poll() {
        guard DiskAccess.check() == .granted else { return }
        timer?.invalidate()
        // macOS is about to quit this app ("Quit & Reopen"), most likely: the reopened
        // copy finishes setup if this one doesn't get the chance.
        UserDefaults.standard.set(true, forKey: AppDelegate.accessJustGranted)
        UserDefaults.standard.synchronize()  // macOS may quit this app any moment now
        Log.app("Full Disk Access granted")
        waitingDots.isHidden = true
        statusLabel.textColor = Brand.teal
        statusLabel.font = .systemFont(ofSize: 13, weight: .semibold)
        openButton.isHidden = true
        openButton.keyEquivalent = ""
        laterButton.isHidden = true
        continueButton.isHidden = false
        continueButton.keyEquivalent = "\r"
        // Switching it on in System Settings makes macOS offer, over there, to quit and
        // reopen Memoreei. That's the next thing to answer, so stay behind it and say so;
        // Continue is for whoever chose Later, or wasn't asked.
        let settingsInFront = NSWorkspace.shared.frontmostApplication?.bundleIdentifier
            .map { $0.hasPrefix("com.apple.systempreferences") || $0 == "com.apple.Settings" } ?? false
        if settingsInFront {
            statusLabel.stringValue = "Access is on. Now click Quit & Reopen when macOS asks."
        } else {
            statusLabel.stringValue = "Memoreei can read your Messages."
            NSApp.activate(ignoringOtherApps: true)
            window?.makeKeyAndOrderFront(nil)
        }
    }

    /// A system prompt over this window, once answered, makes macOS bring back whatever app
    /// was in front before (the browser the DMG came from), burying this window. The
    /// firewall's "accept incoming connections?" waits until this window is done with (the
    /// server listens on loopback until then), but should one arrive anyway, it's
    /// UserNotificationCenter's: come back to the front when that steps aside.
    private func watchForSystemPrompts() {
        guard promptObserver == nil else { return }
        promptObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didDeactivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            guard app?.bundleIdentifier == "com.apple.UserNotificationCenter" else { return }
            // After macOS has finished handing the front back to the previous app.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                guard let window = self?.window, window.isVisible else { return }
                NSApp.activate(ignoringOtherApps: true)
                window.makeKeyAndOrderFront(nil)
            }
        }
    }

    private func stopWatching() {
        if let observer = promptObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
            promptObserver = nil
        }
    }

    @objc private func openSettings() {
        NSWorkspace.shared.open(DiskAccess.paneURL)
    }

    @objc private func notNow() { close(granted: false) }
    @objc private func finish() { close(granted: true) }

    private func close(granted: Bool) {
        timer?.invalidate()
        stopWatching()
        window?.delegate = nil
        window?.close()
        onDone(granted)
    }

    func windowWillClose(_ notification: Notification) {
        timer?.invalidate()
        stopWatching()
        onDone(DiskAccess.check() == .granted)
    }
}

/// The app's icon, which can be dragged into the Full Disk Access list: it carries a
/// file URL to this very bundle, which is what the list wants.
final class DraggableAppIcon: NSImageView, NSDraggingSource {
    init() {
        super.init(frame: .zero)
        image = NSWorkspace.shared.icon(forFile: Bundle.main.bundlePath)
        imageScaling = .scaleProportionallyUpOrDown
        toolTip = "Drag into the Full Disk Access list"
        unregisterDraggedTypes()  // a source, not a drop target
    }

    required init?(coder: NSCoder) { fatalError() }

    override func mouseDown(with event: NSEvent) {
        let item = NSDraggingItem(pasteboardWriter: Bundle.main.bundleURL as NSURL)
        item.setDraggingFrame(bounds, contents: image)
        beginDraggingSession(with: [item], event: event, source: self)
    }

    func draggingSession(_ session: NSDraggingSession,
                         sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        .copy
    }

    override func resetCursorRects() { addCursorRect(bounds, cursor: .openHand) }
}

/// The things the user will see in System Settings, drawn to look like them: the
/// setup window shows these rather than describing them.
enum Picture {
    static let size: CGFloat = 72

    /// macOS's own gold padlock, as on System Preferences' lock button.
    static func lock() -> NSView {
        let path = "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/LockedIcon.icns"
        if let image = NSImage(contentsOfFile: path) {
            let view = NSImageView(image: image)
            view.imageScaling = .scaleProportionallyUpOrDown
            return sized(view)
        }
        return symbol("lock.fill", NSColor(srgbRed: 0.85, green: 0.65, blue: 0.13, alpha: 1))
    }

    /// A ticked checkbox in the accent colour, as in System Preferences' list.
    static func checkbox() -> NSView { symbol("checkmark.square.fill", .controlAccentColor) }

    /// The network, for the firewall's question.
    static func network() -> NSView { symbol("network", Brand.teal) }

    /// A switch, on, as in System Settings' list.
    static func switchOn() -> NSView { sized(SwitchOn()) }

    private static func symbol(_ name: String, _ tint: NSColor) -> NSView {
        let image = NSImage(systemSymbolName: name, accessibilityDescription: nil)!
            .withSymbolConfiguration(.init(pointSize: size * 0.75, weight: .regular))!
        let view = NSImageView(image: image)
        view.contentTintColor = tint
        return sized(view)
    }

    private static func sized(_ view: NSView) -> NSView {
        view.translatesAutoresizingMaskIntoConstraints = false
        view.widthAnchor.constraint(equalToConstant: size).isActive = true
        view.heightAnchor.constraint(equalToConstant: size).isActive = true
        return view
    }

    /// The switch itself: accent capsule, white knob on the right.
    private final class SwitchOn: NSView {
        override func draw(_ dirtyRect: NSRect) {
            let track = NSRect(x: 4, y: bounds.midY - 16, width: bounds.width - 8, height: 32)
            NSColor.controlAccentColor.setFill()
            NSBezierPath(roundedRect: track, xRadius: 16, yRadius: 16).fill()
            NSColor.white.setFill()
            NSBezierPath(ovalIn: NSRect(x: track.maxX - 30, y: track.minY + 2, width: 28, height: 28)).fill()
        }
    }
}

/// A step's number: cream on a teal circle.
final class NumberBadge: NSView {
    private let n: Int
    init(_ n: Int) {
        self.n = n
        super.init(frame: NSRect(x: 0, y: 0, width: 22, height: 22))
        translatesAutoresizingMaskIntoConstraints = false
        widthAnchor.constraint(equalToConstant: 22).isActive = true
        heightAnchor.constraint(equalToConstant: 22).isActive = true
    }
    required init?(coder: NSCoder) { fatalError() }
    override func draw(_ dirtyRect: NSRect) {
        Brand.teal.setFill()
        NSBezierPath(ovalIn: bounds).fill()
        let text = NSAttributedString(string: "\(n)", attributes: [
            .font: NSFont.systemFont(ofSize: 12, weight: .bold), .foregroundColor: Brand.cream,
        ])
        let size = text.size()
        text.draw(at: NSPoint(x: (bounds.width - size.width) / 2, y: (bounds.height - size.height) / 2))
    }
}

/// The amber dashed frame around the icon to drag.
final class DashedBox: NSStackView {
    convenience init(views: [NSView]) {
        self.init()
        setViews(views, in: .center)
        orientation = .vertical
        alignment = .centerX
        spacing = 8
        edgeInsets = NSEdgeInsets(top: 16, left: 0, bottom: 12, right: 0)
    }
    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 14, yRadius: 14)
        path.lineWidth = 2
        path.setLineDash([6, 4], count: 2, phase: 0)
        Brand.amber.setStroke()
        path.stroke()
    }
}

/// A note on the pale panel colour.
final class Panel: NSView {
    init(text: NSAttributedString) {
        super.init(frame: .zero)
        let field = NSTextField(labelWithAttributedString: text)
        field.lineBreakMode = .byWordWrapping
        field.maximumNumberOfLines = 0
        field.translatesAutoresizingMaskIntoConstraints = false
        addSubview(field)
        NSLayoutConstraint.activate([
            field.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 16),
            field.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -16),
            field.topAnchor.constraint(equalTo: topAnchor, constant: 12),
            field.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -12),
        ])
        translatesAutoresizingMaskIntoConstraints = false
    }
    required init?(coder: NSCoder) { fatalError() }
    override func draw(_ dirtyRect: NSRect) {
        Brand.panel.setFill()
        NSBezierPath(roundedRect: bounds, xRadius: 14, yRadius: 14).fill()
    }
}

/// Three dots fading in turn, like someone typing: waiting for the grant.
final class TypingDots: NSView {
    private var phase = 0
    private var timer: Timer?
    override init(frame: NSRect) {
        super.init(frame: NSRect(x: 0, y: 0, width: 26, height: 14))
        translatesAutoresizingMaskIntoConstraints = false
        widthAnchor.constraint(equalToConstant: 26).isActive = true
        heightAnchor.constraint(equalToConstant: 14).isActive = true
    }
    convenience init() { self.init(frame: .zero) }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidMoveToWindow() {
        timer?.invalidate()
        guard window != nil, !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 0.4, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.phase = (self.phase + 1) % 3
            self.needsDisplay = true
        }
    }
    override func draw(_ dirtyRect: NSRect) {
        let ink = NSColor(name: nil) { appearance in
            appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? Brand.cream : Brand.deepTeal
        }
        for i in 0..<3 {
            ink.withAlphaComponent([1, 0.55, 0.25][(i - phase + 3) % 3]).setFill()
            NSBezierPath(ovalIn: NSRect(x: CGFloat(i) * 10, y: 4, width: 6, height: 6)).fill()
        }
    }
}

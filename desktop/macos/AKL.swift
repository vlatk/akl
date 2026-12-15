import AppKit
import Foundation
import WebKit

final class Host: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    let resources = Bundle.main.resourceURL!
    let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Any Karaoke Locally", isDirectory: true)
    var components: URL { support.appendingPathComponent("components-v1", isDirectory: true) }
    var window: NSWindow!
    var stage: NSWindow?
    var stageView: WKWebView?
    var web: WKWebView?
    var origin: URL?
    var server: Process?
    var setup: Process?
    var serverInput: Pipe?
    var log = NSTextView()
    var install = NSButton()
    var activity = NSProgressIndicator()

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let root = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit Any Karaoke Locally", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        root.submenu = appMenu
        menu.addItem(root)
        NSApp.mainMenu = menu

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1080, height: 730),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Any Karaoke Locally"
        window.minSize = NSSize(width: 800, height: 600)
        window.center()
        showSetup()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        if ready { startPlayer() }
    }

    var ready: Bool {
        FileManager.default.fileExists(atPath: components.appendingPathComponent("ready").path)
    }

    func showSetup() {
        let background = NSView()
        background.wantsLayer = true
        background.layer?.backgroundColor = NSColor(calibratedRed: 0.09, green: 0.12, blue: 0.15, alpha: 1).cgColor
        background.appearance = NSAppearance(named: .darkAqua)
        window.contentView = background
        let title = NSTextField(labelWithString: "AKL  /  KARAOKE")
        title.font = .systemFont(ofSize: 31, weight: .heavy)
        title.textColor = .systemCyan
        #if arch(arm64)
        let device = "Apple Silicon · Metal where available"
        #else
        let device = "Intel Mac · CPU separation"
        #endif
        let description = NSTextField(wrappingLabelWithString: "One-time component setup\n\(device)")
        description.font = .systemFont(ofSize: 16, weight: .semibold)
        install = NSButton(title: "Download components", target: self, action: #selector(installComponents))
        install.bezelStyle = .rounded
        install.keyEquivalent = "\r"
        activity = NSProgressIndicator()
        activity.style = .spinning
        activity.isDisplayedWhenStopped = false
        let buttons = NSStackView(views: [install, activity])
        buttons.spacing = 12

        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        log = NSTextView()
        log.isEditable = false
        log.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        log.textContainerInset = NSSize(width: 9, height: 7)
        log.autoresizingMask = [.width]
        log.isHorizontallyResizable = false
        log.isVerticallyResizable = true
        scroll.documentView = log
        let stack = NSStackView(views: [title, description, buttons, scroll])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 15
        stack.translatesAutoresizingMaskIntoConstraints = false
        background.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: background.leadingAnchor, constant: 28),
            stack.trailingAnchor.constraint(equalTo: background.trailingAnchor, constant: -28),
            stack.topAnchor.constraint(equalTo: background.topAnchor, constant: 26),
            stack.bottomAnchor.constraint(equalTo: background.bottomAnchor, constant: -28),
            scroll.widthAnchor.constraint(equalTo: stack.widthAnchor),
            scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 170)
        ])
        append("Downloads Python, PyTorch, Demucs, FFmpeg, yt-dlp and Deno into your AKL folder.\n")
    }

    func append(_ text: String) {
        log.textStorage?.append(NSAttributedString(string: text, attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 12, weight: .regular),
            .foregroundColor: NSColor.labelColor
        ]))
        log.scrollToEndOfDocument(nil)
    }

    @objc func installComponents() {
        if ready { startPlayer(); return }
        guard setup == nil else { return }
        install.isEnabled = false
        activity.startAnimation(nil)
        let child = Process()
        child.executableURL = URL(fileURLWithPath: "/bin/bash")
        child.arguments = [resources.appendingPathComponent("setup-components.sh").path, support.path]
        let output = Pipe()
        child.standardOutput = output
        child.standardError = output
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let bytes = handle.availableData
            if bytes.isEmpty { handle.readabilityHandler = nil; return }
            let message = String(decoding: bytes, as: UTF8.self)
            DispatchQueue.main.async { self?.append(message) }
        }
        child.terminationHandler = { [weak self] process in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.setup = nil
                self.install.isEnabled = true
                self.activity.stopAnimation(nil)
                if process.terminationStatus == 0 && self.ready { self.startPlayer() }
                else { self.append("\nSetup could not complete. You can retry.\n") }
            }
        }
        do {
            try child.run()
            setup = child
        } catch {
            install.isEnabled = true
            activity.stopAnimation(nil)
            append("\(error.localizedDescription)\n")
        }
    }

    func startPlayer() {
        guard server == nil else { return }
        let child = Process()
        let input = Pipe()
        let output = Pipe()
        child.executableURL = components.appendingPathComponent("python/bin/python3")
        child.currentDirectoryURL = resources
        child.arguments = ["-E", "-s", "-B", "-m", "karaoke", "--no-browser", "--stop-on-stdin"]
        var environment = ProcessInfo.processInfo.environment
        environment["AKL_TOOL_DIR"] = components.appendingPathComponent("bin").path
        environment["KARAOKE_WEIGHTS"] = components.appendingPathComponent("models/955717e8-8726e21a.th").path
        child.environment = environment
        child.standardInput = input
        child.standardOutput = output
        child.standardError = FileHandle.standardError

        do {
            try child.run()
            server = child
            serverInput = input
            install.isEnabled = false
            activity.startAnimation(nil)
            DispatchQueue.global(qos: .userInitiated).async {
                let handle = output.fileHandleForReading
                var line = Data()
                while let data = try? handle.read(upToCount: 1), let byte = data.first, byte != 10, line.count < 150 {
                    line.append(byte)
                }
                let address = URL(string: String(decoding: line, as: UTF8.self))
                DispatchQueue.main.async { self.openPlayer(address) }
            }
        } catch {
            append("\(error.localizedDescription)\n")
        }
    }

    func openPlayer(_ address: URL?) {
        guard let address = address, address.scheme == "http", address.host == "127.0.0.1",
              address.port != nil else {
            if let server = server, server.isRunning { server.terminate() }
            server = nil
            install.title = "Open AKL"
            install.isEnabled = true
            activity.stopAnimation(nil)
            append("The local player did not start.\n")
            return
        }
        origin = address
        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []
        config.userContentController.add(self, name: "aklStage")
        let view = makeWebView(config)
        web = view
        window.contentView = view
        view.load(URLRequest(url: address))
    }

    func makeWebView(_ config: WKWebViewConfiguration) -> WKWebView {
        let view = WKWebView(frame: .zero, configuration: config)
        view.uiDelegate = self
        view.navigationDelegate = self
        return view
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.webView === stageView { stage?.close() }
    }

    func webView(_ view: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        guard url.host == origin?.host, url.port == origin?.port, url.path == "/stage" else {
            if url.scheme == "https" && navigationAction.navigationType == .linkActivated { NSWorkspace.shared.open(url) }
            return nil
        }
        stage?.close()
        let screen = NSScreen.screens.first { $0 !== window.screen } ?? window.screen ?? NSScreen.main!
        let stage = NSWindow(contentRect: screen.frame, styleMask: [.borderless], backing: .buffered, defer: false, screen: screen)
        stage.setFrame(screen.frame, display: true)
        stage.level = NSWindow.Level(rawValue: NSWindow.Level.mainMenu.rawValue + 1)
        stage.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        stage.isReleasedWhenClosed = false
        let view = makeWebView(configuration)
        stage.contentView = view
        stage.makeKeyAndOrderFront(nil)
        self.stage = stage
        stageView = view
        return view
    }

    func webView(_ view: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = !parameters.allowsDirectories
        panel.begin { response in completionHandler(response == .OK ? panel.urls : nil) }
    }

    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.shouldPerformDownload ? .download : .allow)
    }

    func webView(_ view: WKWebView, decidePolicyFor response: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let header = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition")
        decisionHandler(header?.lowercased().hasPrefix("attachment") == true || !response.canShowMIMEType ? .download : .allow)
    }
    func webView(_ view: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ view: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.begin { result in completionHandler(result == .OK ? panel.url : nil) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if setup?.isRunning == true {
            append("\nWait for the current component download to finish.\n")
            return .terminateCancel
        }
        return .terminateNow
    }
    func applicationWillTerminate(_ notification: Notification) {
        try? serverInput?.fileHandleForWriting.write(contentsOf: Data("quit\n".utf8))
        try? serverInput?.fileHandleForWriting.close()
    }
}

let app = NSApplication.shared
let host = Host()
app.setActivationPolicy(.regular)
app.delegate = host
app.run()

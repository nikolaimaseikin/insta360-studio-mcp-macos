// Narrow native gateway. No global input, coordinate clicks, or user-supplied scripts.
import AppKit
import ApplicationServices

func finish(_ object: [String: Any]) -> Never {
    let output = try! JSONSerialization.data(withJSONObject: object)
    FileHandle.standardOutput.write(output)
    exit(0)
}

let bundle = "com.insta360.studio"
let mode = CommandLine.arguments.dropFirst().first ?? "status"
let apps = NSRunningApplication.runningApplications(withBundleIdentifier: bundle)
let trusted = AXIsProcessTrusted()
if mode == "status" {
    finish(["running": !apps.isEmpty, "instances": apps.count, "accessibility": trusted,
            "frontmost": apps.first?.isActive ?? false])
}
guard apps.count == 1, let app = apps.first,
      app.bundleURL?.standardizedFileURL.path == "/Applications/Insta360 Studio.app" else {
    finish(["error": "Open exactly one copy of /Applications/Insta360 Studio.app"])
}
guard trusted else {
    finish(["error": "Accessibility permission missing. File tools work without it. See README."])
}
let root = AXUIElementCreateApplication(app.processIdentifier)
AXUIElementSetMessagingTimeout(root, 1)
func attr(_ node: AXUIElement, _ key: String) -> AnyObject? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(node, key as CFString, &value) == .success else { return nil }
    return value
}
func string(_ node: AXUIElement, _ key: String) -> String {
    (attr(node, key) as? String) ?? ""
}
let windows = attr(root, "AXWindows") as? [AXUIElement] ?? []
guard let window = windows.first(where: {attr($0, "AXMain") as? Bool == true}) ?? windows.first else {
    finish(["error": "No Studio window visible"])
}
let allowed = ["Import", "Импорт", "My Projects", "Мои проекты"]
var visited = 0
var controls = [[String:Any]]()
var matches = [AXUIElement]()
func walk(_ node: AXUIElement, _ depth: Int) {
    guard depth < 16, visited < 600 else { return }
    visited += 1
    let role = string(node, "AXRole")
    let title = [string(node, "AXTitle"), string(node, "AXDescription"),
                 string(node, "AXHelp")].first { !$0.isEmpty } ?? ""
    let enabled = attr(node, "AXEnabled") as? Bool == true
    if !title.isEmpty {
        controls.append(["role": role, "name": String(title.prefix(140)), "enabled": enabled])
        if role == "AXButton", allowed.contains(title), title == mode, enabled {
            matches.append(node)
        }
    }
    for child in attr(node, "AXChildren") as? [AXUIElement] ?? [] { walk(child, depth + 1) }
}
walk(window, 0)
if mode == "inspect" {
    finish(["window": string(window, "AXTitle"), "controls": controls, "truncated": visited >= 600])
}
guard app.isActive, windows.count == 1, matches.count == 1,
      (attr(window, "AXSheets") as? [AXUIElement] ?? []).isEmpty else {
    finish(["error": "Activate Studio with one window and one matching enabled button. Close dialogs first."])
}
let code = AXUIElementPerformAction(matches[0], kAXPressAction as CFString)
finish(["requested": mode, "accepted": code == .success, "axCode": code.rawValue])

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "theme"
import "components"
import "pages"
import "effects"

ApplicationWindow {
    id: window
    objectName: "mainWindow"
    width: 1280
    height: 820
    minimumWidth: 720
    minimumHeight: 520
    visible: true
    title: qsTr("Media Downloader Ultra")
    color: Theme.background

    property int pageIndex: 0
    property bool sheetOpen: false
    onClosing: (close) => {
        var d = TrayBridge.closeDecision()
        if (d === "hide") { close.accepted = false; window.hide(); return }
        if (d === "confirm") { close.accepted = false
            DialogBridge.show(qsTr("Downloads still running"),
                qsTr("Downloads are still running.\n\nQuit and stop them? Progress so far is kept on disk and the queue records them as paused, so they can be resumed next time the app starts."),
                ["Keep running", "Quit"], "quitConfirm", true); return }
        close.accepted = false
        TrayBridge.quitNow()
    }
    Connections { target: DialogBridge
        function onResult(tag, button, value) {
            if (tag !== "quitConfirm") return
            if (button === "Quit") TrayBridge.quitNow(); else TrayBridge.cancelQuit()
        } }
    readonly property var titles: [qsTr("Download"), qsTr("Queue"), qsTr("History"), qsTr("Tools"), qsTr("Settings")]
    readonly property bool hasNow: QueueBridge.hasNow
    onHasNowChanged: if (!hasNow) sheetOpen = false

    Behavior on color { ColorAnimation { duration: Theme.durMedium } }

    // ---- content layer: ambient light + pages. Also the backdrop the glass pieces blur. ----
    Item {
        LayoutMirroring.enabled: Theme.rtl; LayoutMirroring.childrenInherit: true
        id: contentLayer
        anchors.fill: parent
        AmbientGlow { anchors.fill: parent; z: 0 }
        Item {
            id: stage
            anchors.fill: parent
            // Pages stay alive and cross-fade with a small rise, so typed links and scroll positions survive.
            DownloadPage {
                id: downloadPage; objectName: "page0"; anchors.fill: parent
                onToast: (t) => toast.show(t)
            visible: opacity > 0.01; opacity: window.pageIndex === 0 ? 1 : 0; y: window.pageIndex === 0 ? 0 : 12
                Behavior on opacity { NumberAnimation { duration: Theme.durMedium } }
                Behavior on y { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeStandard } }
            }
            QueuePage {
                id: queuePage; objectName: "page1"; anchors.fill: parent
                onGoToDownload: window.pageIndex = 0
                visible: opacity > 0.01; opacity: window.pageIndex === 1 ? 1 : 0; y: window.pageIndex === 1 ? 0 : 12
                Behavior on opacity { NumberAnimation { duration: Theme.durMedium } }
                Behavior on y { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeStandard } }
            }
            HistoryPage {
                id: historyPage; objectName: "page2"; anchors.fill: parent
                visible: opacity > 0.01; opacity: window.pageIndex === 2 ? 1 : 0; y: window.pageIndex === 2 ? 0 : 12
                Behavior on opacity { NumberAnimation { duration: Theme.durMedium } }
                Behavior on y { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeStandard } }
            }
            ToolsPage {
                id: toolsPage; objectName: "page3"; anchors.fill: parent
                visible: opacity > 0.01; opacity: window.pageIndex === 3 ? 1 : 0; y: window.pageIndex === 3 ? 0 : 12
                Behavior on opacity { NumberAnimation { duration: Theme.durMedium } }
                Behavior on y { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeStandard } }
            }
            SettingsPage {
                id: settingsPage; objectName: "page4"; anchors.fill: parent
                onShowDiagnostics: diagnostics.open()
            visible: opacity > 0.01; opacity: window.pageIndex === 4 ? 1 : 0; y: window.pageIndex === 4 ? 0 : 12
                Behavior on opacity { NumberAnimation { duration: Theme.durMedium } }
                Behavior on y { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeStandard } }
            }
        }
    }

    // ---- floating layer ----
    // fade so content scrolling under the header never collides with the title
    Rectangle {
        LayoutMirroring.enabled: Theme.rtl; LayoutMirroring.childrenInherit: true
        x: 0; y: 0; width: parent.width; height: Theme.headerHeight + Theme.floatInset * 2
        gradient: Gradient { GradientStop { position: 0; color: Theme.background }
                             GradientStop { position: 0.7; color: Qt.rgba(Theme.background.r, Theme.background.g, Theme.background.b, 0.9) }
                             GradientStop { position: 1; color: "transparent" } }
    }
    FloatingNav {
        LayoutMirroring.enabled: Theme.rtl; LayoutMirroring.childrenInherit: true
        id: nav
        objectName: "nav"
        x: Theme.floatInset; anchors.verticalCenter: parent.verticalCenter
        blurSource: contentLayer
        currentIndex: window.pageIndex
        onDestinationSelected: (i) => window.pageIndex = i
    }
    FloatingHeader {
        LayoutMirroring.enabled: Theme.rtl; LayoutMirroring.childrenInherit: true
        id: header
        x: Theme.navWidth + Theme.floatInset * 2; y: Theme.floatInset
        width: parent.width - x - Theme.floatInset - 8
        title: window.titles[window.pageIndex]
        blurSource: contentLayer
        onSearchRequested: { window.pageIndex = 0; downloadPage.focusLink() }
        onMenuRequested: (a) => { appMenu.popup(a, 0, a.height + 6) }
    }
    Banners {
        objectName: "banners"
        x: Theme.navWidth + Theme.floatInset * 2; y: Theme.headerHeight + Theme.floatInset * 2
        width: Math.min(900, parent.width - x - Theme.floatInset - 8)
    }
    NowDownloadingDock {
        id: dock
        x: Theme.navWidth + Theme.floatInset * 2
        width: Math.min(640, parent.width - x - Theme.floatInset - 8)
        y: parent.height - height - Theme.floatInset
        sourceItem: contentLayer
        visible: QueueBridge.hasWork && window.pageIndex !== 1 && !window.sheetOpen
        activeCount: QueueBridge.activeCount; waitingCount: QueueBridge.queuedCount; failedCount: QueueBridge.failedCount
        progress: QueueBridge.overallProgress; speedText: QueueBridge.totalSpeedText; currentTitle: QueueBridge.nowTitle
        onOpenDetails: if (QueueBridge.hasNow) window.sheetOpen = true
        onOpenQueue: window.pageIndex = 1
        onPauseAll: QueueBridge.pauseAll()
        onResumeAll: QueueBridge.resumeAll()
        onRetryFailed: QueueBridge.retryFailed()
    }
    NowDownloadingSheet {
        LayoutMirroring.enabled: Theme.rtl; LayoutMirroring.childrenInherit: true
        id: sheet
        x: 0; width: parent.width; height: parent.height
        open: window.sheetOpen
        title: QueueBridge.nowTitle; uploader: QueueBridge.nowSubtitle; formatText: Math.round(QueueBridge.nowProgress * 100) + "%"
        progress: QueueBridge.nowProgress; paused: QueueBridge.nowPaused
        elapsedText: ""; remainingText: ""
        onCloseRequested: window.sheetOpen = false
        onToggled: QueueBridge.toggleNow()
    }
    // Artwork recolours the interface while the detail sheet is open (placeholder seed until real thumbnails are wired).
    onSheetOpenChanged: if (sheetOpen) ThemeBridge.setContentSeed("#C2603E"); else ThemeBridge.clearContentSeed()

    Connections { target: QueueBridge; function onMessage(text) { toast.show(text) } }
    Connections { target: EngineBridge; function onMessage(text) { toast.show(text) } }
    Connections { target: AnalyzeBridge; function onMessage(text) { toast.show(text) } }
    Connections { target: SettingsBridge; function onMessage(text) { toast.show(text) } }
    Connections { target: EditorBridge; function onMessage(text) { toast.show(text) } }
    Connections { target: ToolsBridge; function onMessage(text) { toast.show(text) } }
    Connections { target: HistoryBridge; function onMessage(text) { toast.show(text) } }

    Toast {
        id: toast
        anchors.horizontalCenter: parent.horizontalCenter
        y: parent.height - height - Theme.dockHeight - Theme.floatInset * 2
        blurSource: contentLayer
    }

    AppDialog {
        id: diagnostics
        title: qsTr("Interface diagnostics")
        showReject: false
        acceptText: qsTr("Close")
        ColumnLayout {
            width: parent.width; spacing: 12
            RowLayout { Layout.fillWidth: true; spacing: 10
                Repeater {
                    model: [ { k: qsTr("Theme"), v: ThemeBridge.themeName }, { k: qsTr("Effects"), v: ThemeBridge.profile },
                             { k: qsTr("Motion"), v: Theme.reducedMotion ? qsTr("Reduced") : qsTr("Full") } ]
                    delegate: Rectangle {
                        required property var modelData
                        Layout.fillWidth: true; implicitHeight: 84; radius: 24; color: Theme.secondaryContainer
                        Column { anchors.centerIn: parent; spacing: 4
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.v; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(20); font.weight: Font.Black; color: Theme.fgSecondaryContainer }
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.k; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted } }
                    }
                }
            }
            Repeater {
                model: [ { k: qsTr("Blur"), v: Theme.blur ? qsTr("On") : qsTr("Off") }, { k: qsTr("Shadows"), v: Theme.shadows ? qsTr("On") : qsTr("Off") },
                         { k: qsTr("Glow"), v: Theme.glow ? qsTr("On") : qsTr("Off") }, { k: qsTr("System reduced motion"), v: AccessibilityBridge.osReducedMotion ? qsTr("Yes") : qsTr("No") },
                         { k: qsTr("Accent seed"), v: ThemeBridge.seedColor } ]
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Text { text: modelData.k; Layout.fillWidth: true; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); color: Theme.textMuted }
                    Text { text: modelData.v; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); font.weight: Font.DemiBold; color: Theme.text }
                }
            }
        }
    }

    EditorDialog { id: editorDialog }
    AppMenu { id: appMenu; onPaletteRequested: palette.openPalette() }
    CommandPalette { id: palette }
    AppActionsHost { id: actionsHost; linkField: downloadPage.linkField
                     onThemeToggle: ThemeBridge.toggleTheme(); onFocusLinks: { window.pageIndex = 0; downloadPage.focusLink() } }
    Connections { target: AppBridge; function onMessage(text) { toast.show(text) }
                  function onPageRequested(i) { window.pageIndex = i }
                  function onQuitRequested() { TrayBridge.requestQuit() } }
    function searchPage() { return [downloadPage, queuePage, historyPage, toolsPage, settingsPage][window.pageIndex] }
    Shortcut { sequence: "Ctrl+K"; onActivated: palette.openPalette() }
    Shortcut { sequence: "F1"; onActivated: AppBridge.showShortcuts() }
    Shortcut { sequence: "F5"; onActivated: AppBridge.checkDependencies() }
    Shortcut { sequence: "Ctrl+Q"; onActivated: TrayBridge.requestQuit() }
    Shortcut { sequence: "Ctrl+N"; onActivated: { window.pageIndex = 0; downloadPage.focusLink() } }
    Shortcut { sequence: "Ctrl+O"; onActivated: AppBridge.run("import") }
    Shortcut { sequence: "Ctrl+S"; onActivated: AppBridge.run("export") }
    Shortcut { sequence: "Ctrl+D"; onActivated: { window.pageIndex = 0; downloadPage.submit() } }
    Shortcut { sequence: "Ctrl+F"; onActivated: { var p = window.searchPage(); if (p && p.focusSearch) p.focusSearch(); else { window.pageIndex = 2; historyPage.focusSearch() } } }
    Shortcut { sequence: "Escape"; onActivated: { var p = window.searchPage(); if (p && p.clearSearch) p.clearSearch() } }
    MessageHost { id: messageHost }

    // Keyboard: Ctrl+1..5 jump between pages.
    Repeater {
        model: 5
        delegate: Item {
            required property int index
            Shortcut { sequence: "Ctrl+" + (index + 1); onActivated: window.pageIndex = index }
        }
    }
}

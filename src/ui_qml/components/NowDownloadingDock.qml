import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

// Global download bar (hidden on the Queue tab): how much is going on, overall progress and speed, and the
// batch actions. Per-item control stays in the Queue; no previous/next here.
GlassSurface {
    id: root
    objectName: "dock"
    property int activeCount: 0
    property int waitingCount: 0
    property int failedCount: 0
    property real progress: 0
    property string speedText: ""
    property string currentTitle: ""
    property Item sourceItem: null
    signal openQueue()
    signal openDetails()
    signal pauseAll()
    signal resumeAll()
    signal retryFailed()
    readonly property string summaryText: {
        var parts = []
        if (activeCount > 0) parts.push(qsTr("%1 downloading").arg(activeCount))
        if (waitingCount > 0) parts.push(qsTr("%1 waiting").arg(waitingCount))
        if (failedCount > 0) parts.push(qsTr("%1 failed").arg(failedCount))
        return parts.join("  ·  ")
    }
    height: Theme.dockHeight; cornerRadius: height / 2
    tint: Theme.secondaryContainer
    blurSource: sourceItem
    Accessible.role: Accessible.Pane
    Accessible.name: qsTr("Downloads: %1. %2% complete").arg(summaryText).arg(Math.round(progress * 100))

    RowLayout {
        anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 12; spacing: Theme.sp(10)
        Rectangle {
            Layout.preferredWidth: 52; Layout.preferredHeight: 52; radius: 26; color: Theme.primaryContainer
            Icon { anchors.centerIn: parent; name: "download"; size: 24; color: Theme.fgPrimaryContainer }
            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.openDetails() }
        }
        ColumnLayout {
            Layout.fillWidth: true; Layout.minimumWidth: 60; spacing: 3
            Text { Layout.fillWidth: true; elide: Text.ElideRight; text: root.summaryText
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); font.weight: Font.DemiBold; color: Theme.fgSecondaryContainer }
            Text { Layout.fillWidth: true; elide: Text.ElideRight
                   text: [Math.round(root.progress * 100) + "%", root.speedText].filter(function (x) { return x !== "" }).join("  ·  ")
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
            Rectangle { Layout.fillWidth: true; height: 3; radius: 1.5; color: Theme.outlineVariant
                Rectangle { width: parent.width * Math.max(0, Math.min(1, root.progress)); height: parent.height; radius: 1.5; color: Theme.primary
                            Behavior on width { enabled: !Theme.reducedMotion; NumberAnimation { duration: 260 } } } }
        }
        CircleButton { objectName: "dockToggle"; tone: "filled"; diameter: 46
                       iconName: root.activeCount > 0 ? "pause" : "play"
                       tooltip: root.activeCount > 0 ? qsTr("Pause all") : qsTr("Resume all")
                       onClicked: root.activeCount > 0 ? root.pauseAll() : root.resumeAll() }
        CircleButton { objectName: "dockRetry"; diameter: 40; iconName: "refresh"; visible: root.failedCount > 0
                       tooltip: qsTr("Retry failed"); onClicked: root.retryFailed() }
        CircleButton { objectName: "dockQueue"; diameter: 40; iconName: "list"; tooltip: qsTr("Open queue"); onClicked: root.openQueue() }
        CircleButton { objectName: "dockMore"; diameter: 40; iconName: "more"; tooltip: qsTr("More"); onClicked: menu.popup()
            Menu {
                id: menu
                MenuItem { text: qsTr("Pause all"); onTriggered: root.pauseAll() }
                MenuItem { text: qsTr("Resume all"); onTriggered: root.resumeAll() }
                MenuItem { text: qsTr("Retry failed"); enabled: root.failedCount > 0; onTriggered: root.retryFailed() }
                MenuSeparator { }
                MenuItem { text: qsTr("Open queue"); onTriggered: root.openQueue() }
                MenuItem { text: qsTr("Current download details"); enabled: root.currentTitle !== ""; onTriggered: root.openDetails() }
            }
        }
    }
}

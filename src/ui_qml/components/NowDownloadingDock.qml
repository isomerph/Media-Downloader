import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Floating mini "now downloading" pill: artwork, title, thin progress, round pause + tonal next.
GlassSurface {
    id: root
    objectName: "dock"
    property string title: ""
    property string subtitle: ""
    property real progress: 0
    property bool paused: false
    property Item sourceItem: null
    signal opened()
    signal toggled()
    signal skipped()
    height: Theme.dockHeight; cornerRadius: height / 2
    tint: Theme.secondaryContainer
    blurSource: sourceItem
    Accessible.role: Accessible.Button
    Accessible.name: qsTr("Now downloading: %1. Open details.").arg(title)
    Accessible.onPressAction: root.opened()

    MouseArea { anchors.fill: parent; onClicked: root.opened(); cursorShape: Qt.PointingHandCursor }

    Rectangle {   // artwork placeholder, tinted from the current seed
        id: art
        x: 10; anchors.verticalCenter: parent.verticalCenter
        width: 52; height: 52; radius: 26
        color: Theme.primaryContainer
        Icon { anchors.centerIn: parent; name: "download"; size: 24; color: Theme.fgPrimaryContainer }
    }
    Column {
        anchors.left: art.right; anchors.leftMargin: 12
        anchors.right: btns.left; anchors.rightMargin: 12
        anchors.verticalCenter: parent.verticalCenter; spacing: 3
        Text { width: parent.width; text: root.title; elide: Text.ElideRight
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(15); font.weight: Font.DemiBold; color: Theme.fgSecondaryContainer }
        Text { width: parent.width; text: root.subtitle; elide: Text.ElideRight
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
        Rectangle { width: parent.width; height: 3; radius: 1.5; color: Theme.outlineVariant
            Rectangle { width: parent.width * Math.max(0, Math.min(1, root.progress)); height: parent.height; radius: 1.5; color: Theme.primary
                        Behavior on width { enabled: !Theme.reducedMotion; NumberAnimation { duration: 260 } } } }
    }
    Row {
        id: btns
        anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
        CircleButton { objectName: "dockToggle"; tone: "filled"; diameter: 48; iconName: root.paused ? "play" : "pause"
                       tooltip: root.paused ? qsTr("Resume download") : qsTr("Pause download"); onClicked: root.toggled() }
        CircleButton { diameter: 44; iconName: "next"; tooltip: qsTr("Skip to next in queue"); onClicked: root.skipped() }
    }
}

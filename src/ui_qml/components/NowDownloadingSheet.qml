import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Immersive detail sheet (the "Now Playing" of a downloader): artwork fades into the seed colour,
// big title, progress with a draggable-looking thumb, format chip and primary controls.
Item {
    id: root
    objectName: "sheet"
    property bool open: false
    property string title: ""
    property string uploader: ""
    property string formatText: ""
    property real progress: 0
    property bool paused: false
    property string elapsedText: "0:00"
    property string remainingText: "-0:00"
    signal closeRequested()
    signal toggled()

    visible: y < height - 1 || open
    y: open ? 0 : height
    Behavior on y { NumberAnimation { duration: Theme.dur(380); easing.type: Easing.OutCubic } }
    Keys.onEscapePressed: root.closeRequested()
    onOpenChanged: if (open) forceActiveFocus()

    // full-bleed: seed colour fading to the background
    Rectangle { anchors.fill: parent; color: Theme.background }
    Rectangle {
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        height: parent.height * 0.62
        gradient: Gradient { GradientStop { position: 0; color: Theme.primaryContainer }
                             GradientStop { position: 1; color: Theme.background } }
    }
    MouseArea { anchors.fill: parent }   // swallow clicks beneath

    ColumnLayout {
        id: col
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top; anchors.topMargin: 28
        anchors.bottom: parent.bottom; anchors.bottomMargin: 28
        width: Math.min(560, parent.width - 48)
        spacing: 16

        RowLayout { Layout.fillWidth: true
            CircleButton { objectName: "sheetClose"; iconName: "chevron"; rotation: 90; tooltip: qsTr("Close details"); onClicked: root.closeRequested() }
            Item { Layout.fillWidth: true }
            Text { text: qsTr("Now downloading"); font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); font.weight: Font.DemiBold; color: Theme.fgPrimaryContainer }
            Item { Layout.fillWidth: true }
            Item { width: 48; height: 48 }
        }
        Rectangle {   // artwork
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: Math.min(280, col.width * 0.6); Layout.preferredHeight: Layout.preferredWidth
            Layout.fillHeight: false
            radius: 36; color: Theme.secondaryContainer
            border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.14)
            Icon { anchors.centerIn: parent; name: "video"; size: 72; color: Theme.fgSecondaryContainer }
        }
        ColumnLayout { Layout.fillWidth: true; spacing: 4
            Text { Layout.fillWidth: true; text: root.title; elide: Text.ElideRight; maximumLineCount: 2; wrapMode: Text.Wrap
                   font.family: Theme.displayFamily; font.pixelSize: Theme.fs(26); font.weight: Font.Black; color: Theme.text }
            Text { Layout.fillWidth: true; text: root.uploader; elide: Text.ElideRight
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(15); color: Theme.textMuted }
        }
        WavyProgress { Layout.fillWidth: true; value: root.progress; accessibleName: qsTr("Download progress") }
        RowLayout { Layout.fillWidth: true
            Text { text: root.elapsedText; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
            Item { Layout.fillWidth: true }
            Rectangle { radius: 14; height: 28; width: fmt.implicitWidth + 24; color: Theme.secondaryContainer
                Text { id: fmt; anchors.centerIn: parent; text: root.formatText + "  ›"; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); font.weight: Font.Medium; color: Theme.fgSecondaryContainer } }
            Item { Layout.fillWidth: true }
            Text { text: root.remainingText; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
        }
        RowLayout { Layout.alignment: Qt.AlignHCenter; spacing: 14
            CircleButton { diameter: 56; iconName: "prev"; tooltip: qsTr("Previous download") }
            GlassButton { objectName: "sheetToggle"; implicitWidth: 168; implicitHeight: 64
                          text: root.paused ? qsTr("Resume") : qsTr("Pause"); iconName: root.paused ? "play" : "pause"; onClicked: root.toggled() }
            CircleButton { diameter: 56; iconName: "next"; tooltip: qsTr("Next download") }
        }
        RowLayout { Layout.fillWidth: true; spacing: 10
            GlassButton { Layout.fillWidth: true; variant: "tonal"; text: qsTr("Folder"); iconName: "folder" }
            GlassButton { Layout.fillWidth: true; variant: "tonal"; text: qsTr("Details"); iconName: "info" }
            GlassButton { Layout.fillWidth: true; variant: "tonal"; text: qsTr("Cancel"); iconName: "close" }
        }
        Item { Layout.fillHeight: true }
    }
}

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

// One download in the queue. Presentation only: Python owns the job state and passes plain values.
GlassCard {
    id: root
    property string title: ""
    property string subtitle: ""
    property string thumb: ""
    property real progress: 0
    property string status: "queued"      // queued | downloading | done | failed | paused
    property string speedText: ""
    property string etaText: ""
    property bool showActions: false
    signal actionRequested(string action)

    implicitHeight: 104
    cornerRadius: Theme.radiusXl
    interactive: true
    readonly property color statusColor: status === "done" ? Theme.accentDone
        : status === "failed" ? Theme.accentFailed
        : status === "downloading" ? Theme.accentDownloading : Theme.textMuted
    readonly property string statusText: status === "done" ? qsTr("Completed")
        : status === "failed" ? qsTr("Failed")
        : status === "downloading" ? qsTr("Downloading")
        : status === "paused" ? qsTr("Paused") : status === "canceled" ? qsTr("Canceled") : qsTr("Queued")
    Accessible.role: Accessible.ListItem
    Accessible.name: title + ", " + statusText + (status === "downloading" ? ", " + Math.round(progress * 100) + "%" : "")

    RowLayout {
        anchors.fill: parent
        anchors.margins: Theme.spaceLg
        spacing: Theme.spaceLg

        Item {               // thumbnail (or tinted placeholder) with a status badge, shape + glyph + colour
            Layout.preferredWidth: 96; Layout.preferredHeight: 56
            Rectangle {
                anchors.fill: parent; radius: 14; clip: true
                color: Qt.rgba(root.statusColor.r, root.statusColor.g, root.statusColor.b, 0.18)
                Image { anchors.fill: parent; source: root.thumb; fillMode: Image.PreserveAspectCrop; asynchronous: true
                        sourceSize.width: 192; visible: root.thumb !== "" && status === Image.Ready }
                Icon { anchors.centerIn: parent; size: 24; color: root.statusColor; visible: root.thumb === ""
                       name: root.status === "done" ? "check" : root.status === "failed" ? "close"
                           : root.status === "downloading" ? "download" : "queue" }
            }
            Rectangle {
                width: 22; height: 22; radius: 11; x: parent.width - 16; y: parent.height - 16
                color: root.statusColor; border.width: 2; border.color: Theme.surfaceContainer
                visible: root.thumb !== ""
                Icon { anchors.centerIn: parent; size: 12; color: Theme.surface
                       name: root.status === "done" ? "check" : root.status === "failed" ? "close"
                           : root.status === "downloading" ? "download" : "queue" }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6
            Text {
                Layout.fillWidth: true
                text: root.title; elide: Text.ElideRight
                font.family: Theme.fontFamily; font.pixelSize: Theme.sizeTitle - 2; font.weight: Font.DemiBold
                color: Theme.text
            }
            Text {
                Layout.fillWidth: true
                text: root.subtitle !== "" ? root.subtitle : root.statusText
                elide: Text.ElideRight
                font.family: Theme.fontFamily; font.pixelSize: Theme.sizeLabel + 1
                color: Theme.textMuted
            }
            ProgressIndicator {
                Layout.fillWidth: true
                value: root.progress
                barColor: root.statusColor
                visible: root.status === "downloading" || root.status === "paused"
            }
        }
        ColumnLayout {
            visible: root.status === "downloading"
            spacing: 2
            Text { text: root.speedText; color: Theme.text; font.family: Theme.fontFamily
                   font.pixelSize: Theme.sizeBody; font.weight: Font.Medium; Layout.alignment: Qt.AlignRight }
            Text { text: root.etaText; color: Theme.textMuted; font.family: Theme.fontFamily
                   font.pixelSize: Theme.sizeLabel; Layout.alignment: Qt.AlignRight }
        }
        Row {   // actions: [primary] [cancel / remove]
            spacing: 8
            visible: root.showActions
            CircleButton {
                diameter: 40
                iconName: root.status === "downloading" ? "pause" : root.status === "failed" ? "refresh" : "play"
                visible: root.status !== "done"
                tooltip: root.status === "downloading" ? qsTr("Pause") : root.status === "failed" ? qsTr("Retry") : qsTr("Start")
                onClicked: root.actionRequested(root.status === "downloading" ? "pause" : root.status === "failed" ? "retry" : "resume")
            }
            CircleButton {
                objectName: "cardMore"; diameter: 40; tone: "tonal"; iconName: "more"; tooltip: qsTr("More actions")
                onClicked: moreMenu.popup()
                Menu {
                    id: moreMenu
                    readonly property bool finished: root.status === "done"
                    readonly property bool live: root.status === "downloading"
                    readonly property bool waiting: root.status === "queued" || root.status === "paused"
                    MenuItem { text: qsTr("Open file"); visible: moreMenu.finished; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("open_file") }
                    MenuItem { text: qsTr("Open folder"); onTriggered: root.actionRequested("open_folder") }
                    MenuItem { text: qsTr("Copy file path"); visible: moreMenu.finished; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("copy_path") }
                    MenuItem { text: qsTr("Copy link"); onTriggered: root.actionRequested("copy_url") }
                    MenuSeparator { visible: moreMenu.waiting; height: visible ? implicitHeight : 0 }
                    MenuItem { text: qsTr("Move to top"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("move_top") }
                    MenuItem { text: qsTr("Move up"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("move_up") }
                    MenuItem { text: qsTr("Move down"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("move_down") }
                    MenuItem { text: qsTr("Move to bottom"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("move_bottom") }
                    MenuItem { text: qsTr("Priority: High"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("priority_High") }
                    MenuItem { text: qsTr("Priority: Normal"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("priority_Normal") }
                    MenuItem { text: qsTr("Priority: Low"); visible: moreMenu.waiting; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("priority_Low") }
                    MenuSeparator { }
                    MenuItem { text: qsTr("Restart"); visible: !moreMenu.live; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("restart") }
                    MenuItem { text: qsTr("Show error details"); visible: root.status === "failed"; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("error_details") }
                    MenuItem { text: qsTr("Delete file from disk"); visible: moreMenu.finished; height: visible ? implicitHeight : 0; onTriggered: root.actionRequested("delete_file") }
                }
            }
            CircleButton {
                diameter: 40; tone: "tonal"
                iconName: (root.status === "done" || root.status === "failed" || root.status === "canceled") ? "trash" : "close"
                tooltip: (root.status === "done" || root.status === "failed" || root.status === "canceled") ? qsTr("Remove from list") : qsTr("Cancel download")
                onClicked: root.actionRequested((root.status === "done" || root.status === "failed" || root.status === "canceled") ? "remove" : "cancel")
            }
        }
    }
}

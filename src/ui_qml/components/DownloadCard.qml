import QtQuick
import QtQuick.Layouts
import "../theme"

// One download in the queue. Presentation only: Python owns the job state and passes plain values.
GlassCard {
    id: root
    property string title: ""
    property string subtitle: ""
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

        Rectangle {          // status chip, shape + colour + glyph so colour is never the only signal
            Layout.preferredWidth: 56; Layout.preferredHeight: 56
            radius: root.status === "downloading" ? 28 : 16
            color: Qt.rgba(root.statusColor.r, root.statusColor.g, root.statusColor.b, 0.18)
            Behavior on radius { NumberAnimation { duration: Theme.durSlow; easing.type: Theme.easeSpring } }
            Icon {
                anchors.centerIn: parent; size: 26; color: root.statusColor
                name: root.status === "done" ? "check" : root.status === "failed" ? "close"
                    : root.status === "downloading" ? "download" : "queue"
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
                diameter: 40; tone: "tonal"
                iconName: (root.status === "done" || root.status === "failed" || root.status === "canceled") ? "trash" : "close"
                tooltip: (root.status === "done" || root.status === "failed" || root.status === "canceled") ? qsTr("Remove from list") : qsTr("Cancel download")
                onClicked: root.actionRequested((root.status === "done" || root.status === "failed" || root.status === "canceled") ? "remove" : "cancel")
            }
        }
    }
}

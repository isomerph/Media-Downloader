import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../components"
import "../theme"

// Live queue: rows come from Python (QueueBridge.model); actions go back to Python.
PageBase {
    id: page
    title: qsTr("Queue")
    signal goToDownload()

    SegmentedChoice {
        objectName: "queueFilter"
        label: qsTr("Queue filter"); current: "all"
        model: [ { label: qsTr("All"), value: "all" }, { label: qsTr("Active"), value: "active" },
                 { label: qsTr("Done"), value: "done" }, { label: qsTr("Failed"), value: "failed" } ]
        onActivated: (value) => { current = value; QueueBridge.setFilter(value) }
    }
    RowLayout {
        Layout.fillWidth: true
        visible: QueueBridge.activeCount + QueueBridge.queuedCount > 0
        Text { Layout.fillWidth: true; leftPadding: 8; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
               text: qsTr("%1 active  ·  %2 waiting").arg(QueueBridge.activeCount).arg(QueueBridge.queuedCount) }
        GlassButton { text: qsTr("Pause all"); variant: "tonal"; iconName: "pause"; onClicked: QueueBridge.pauseAll() }
        GlassButton { text: qsTr("Resume all"); variant: "tonal"; iconName: "play"; onClicked: QueueBridge.resumeAll() }
    }
    Repeater {
        id: rows
        model: QueueBridge.model
        delegate: DownloadCard {
            id: card
            required property var model
            readonly property string itemId: model.itemId
            title: model.title
            subtitle: model.status === "failed" && model.error !== "" ? model.error : model.subtitle
            status: model.status
            progress: model.progress
            speedText: model.speedText
            etaText: model.etaText
            Layout.fillWidth: true
            showActions: true
            onActionRequested: (action) => {
                if (action === "pause") QueueBridge.pause(itemId)
                else if (action === "resume") QueueBridge.resume(itemId)
                else if (action === "retry") QueueBridge.retry(itemId)
                else if (action === "cancel") QueueBridge.cancel(itemId)
                else if (action === "remove") QueueBridge.remove(itemId)
            }
        }
    }
    EmptyState {
        Layout.fillWidth: true; Layout.topMargin: 32
        visible: rows.count === 0
        kind: "empty"; iconName: "queue"
        title: qsTr("Nothing here yet")
        message: qsTr("Paste a link on the Download page and it will appear here with live progress.")
        actionText: qsTr("Add a link")
        onAction: page.goToDownload()
    }
}

import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../components"
import "../theme"

// Live queue: rows come from Python (QueueBridge.model); actions go back to Python.
PageBase {
    id: page
    title: qsTr("Queue")
    function focusSearch() { qSearch.forceActiveFocus(); qSearch.selectAll() }
    function clearSearch() { if (qSearch.text.length) { qSearch.clear(); return true } return false }
    signal goToDownload()

    SegmentedChoice {
        objectName: "queueFilter"
        label: qsTr("Queue filter"); current: "all"
        model: [ { label: qsTr("All"), value: "all" }, { label: qsTr("Active"), value: "active" },
                 { label: qsTr("Done"), value: "done" }, { label: qsTr("Failed"), value: "failed" } ]
        onActivated: (value) => { current = value; QueueBridge.setFilter(value) }
    }
    SearchField {
        id: qSearch; objectName: "queueSearch"; Layout.fillWidth: true
        placeholderText: qsTr("Search the queue")
        onTextChanged: QueueBridge.setSearch(text)
    }
    Rectangle {
        objectName: "undoBar"
        Layout.fillWidth: true; implicitHeight: 48; radius: 16; color: Theme.secondaryContainer
        visible: QueueBridge.undoText !== ""
        RowLayout { anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 8; spacing: 8
            Text { Layout.fillWidth: true; text: QueueBridge.undoText; color: Theme.text; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14) }
            GlassButton { objectName: "undoRemove"; text: qsTr("Undo"); variant: "tonal"; iconName: "undo"; onClicked: QueueBridge.undo() }
            GlassButton { text: qsTr("Dismiss"); variant: "text"; onClicked: QueueBridge.dismissUndo() } }
    }
    Flow {
        Layout.fillWidth: true; spacing: 8
        GlassButton { objectName: "toggleQueueOptions"; variant: "tonal"; iconName: "more"
                      text: queueOptions.visible ? qsTr("Hide queue options") : qsTr("Queue options"); onClicked: queueOptions.visible = !queueOptions.visible }
        GlassButton { objectName: "exportReport"; variant: "tonal"; text: qsTr("Export report…"); onClicked: AppBridge.run("report") }
        GlassButton { objectName: "cleanPartials"; variant: "tonal"; text: qsTr("Clean up partial files…"); onClicked: AppBridge.run("partials") }
    }
    SettingsStrip {
        id: queueOptions; objectName: "queueOptions"; Layout.fillWidth: true; visible: false
        keys: ["max_concurrent_downloads", "max_concurrent_per_domain", "speed_limit", "custom_speed", "scheduled_start",
               "notify_on_complete", "notify_only_when_all_done"]
    }
    Flow {
        Layout.fillWidth: true; spacing: 8
        visible: QueueBridge.failedCount > 0 || QueueBridge.doneCount > 0
        GlassButton { objectName: "retryFailed"; visible: QueueBridge.failedCount > 0; variant: "tonal"; iconName: "refresh"
                      text: qsTr("Retry failed"); onClicked: QueueBridge.retryFailed() }
        GlassButton { objectName: "removeFailed"; visible: QueueBridge.failedCount > 0; variant: "tonal"; iconName: "trash"
                      text: qsTr("Remove failed"); onClicked: QueueBridge.removeFailed() }
        GlassButton { objectName: "clearCompleted"; variant: "text"; text: qsTr("Clear finished"); onClicked: QueueBridge.clearCompleted() }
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
            thumb: model.thumb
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
                else QueueBridge.act(itemId, action)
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

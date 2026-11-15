import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import MDU.Bridge
import "../components"
import "../theme"

PageBase {
    id: page
    title: qsTr("Tools")
    onVisibleChanged: if (visible) ToolsBridge.refreshStorage()
    Component.onCompleted: ToolsBridge.refreshStorage()

    FileDialog { id: exportDialog; fileMode: FileDialog.SaveFile; defaultSuffix: "csv"
                 nameFilters: [qsTr("CSV (*.csv)"), qsTr("JSON (*.json)"), qsTr("HTML report (*.html)")]
                 onAccepted: ToolsBridge.exportHistory(selectedFile.toString()) }
    FileDialog { id: importDialog; fileMode: FileDialog.OpenFile; nameFilters: [qsTr("History files (*.json *.csv)")]
                 onAccepted: ToolsBridge.importHistory(selectedFile.toString()) }
    FolderDialog { id: scanDialog; onAccepted: ToolsBridge.startIntegrity(selectedFolder.toString()) }

    // ---- storage ----
    SectionHeader { section: qsTr("Storage") }
    RowLayout {
        Layout.fillWidth: true; spacing: 10
        Repeater {
            model: [ { v: ToolsBridge.storage.total || "0 B", k: qsTr("Used") }, { v: String(ToolsBridge.storage.files || 0), k: qsTr("Files") },
                     { v: String(ToolsBridge.storage.missing || 0), k: qsTr("Missing") } ]
            delegate: Rectangle {
                required property var modelData
                Layout.fillWidth: true; implicitHeight: 84; radius: 24; color: Theme.secondaryContainer
                Column { anchors.centerIn: parent; spacing: 4
                    Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.v; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(22); font.weight: Font.Black; color: Theme.fgSecondaryContainer }
                    Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.k; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted } }
            }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; spacing: 3; visible: siteRepeater.count > 0
        Repeater {
            id: siteRepeater
            model: ToolsBridge.storage.sites || []
            delegate: ListRow {
                required property var modelData
                required property int index
                Layout.fillWidth: true; implicitHeight: 60; chevron: false; iconName: "cloud"
                position: siteRepeater.count === 1 ? "single" : index === 0 ? "first" : index === siteRepeater.count - 1 ? "last" : "middle"
                title: modelData.name; subtitle: qsTr("%1 files").arg(modelData.count)
                Text { text: modelData.size; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); font.weight: Font.DemiBold; color: Theme.text; anchors.verticalCenter: parent ? parent.verticalCenter : undefined }
            }
        }
    }

    // ---- library ----
    SectionHeader { section: qsTr("Library") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow { objectName: "exportRow"; Layout.fillWidth: true; position: "first"; title: qsTr("Export history"); subtitle: qsTr("CSV, JSON or an HTML report"); iconName: "download"
                  onClicked: exportDialog.open() }
        ListRow { objectName: "importRow"; Layout.fillWidth: true; position: "last"; title: qsTr("Import history"); subtitle: qsTr("From a JSON or CSV export"); iconName: "add"
                  onClicked: importDialog.open() }
    }

    // ---- integrity ----
    SectionHeader { section: qsTr("Integrity check") }
    Rectangle {
        Layout.fillWidth: true; radius: 28; color: Theme.surfaceContainer
        implicitHeight: scanCol.implicitHeight + 32
        ColumnLayout {
            id: scanCol
            anchors.fill: parent; anchors.margins: 16; spacing: 10
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                   text: qsTr("Checks every media file in a folder and flags damaged or cut-off downloads.") }
            WavyProgress { Layout.fillWidth: true; visible: ToolsBridge.scan.running
                           value: ToolsBridge.scan.total > 0 ? ToolsBridge.scan.checked / ToolsBridge.scan.total : 0
                           accessibleName: qsTr("Integrity check progress") }
            Text { Layout.fillWidth: true; elide: Text.ElideMiddle; visible: ToolsBridge.scan.running; color: Theme.textMuted
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); text: ToolsBridge.scan.checked + " / " + ToolsBridge.scan.total + "  " + ToolsBridge.scan.current }
            Text { Layout.fillWidth: true; visible: ToolsBridge.scan.done; wrapMode: Text.Wrap; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)
                   color: ToolsBridge.scan.failed > 0 ? Theme.danger : Theme.success
                   text: ToolsBridge.scan.failed > 0 ? qsTr("%1 of %2 files have problems").arg(ToolsBridge.scan.failed).arg(ToolsBridge.scan.checked)
                                                      : qsTr("All %1 files look fine").arg(ToolsBridge.scan.checked) }
            Repeater {
                model: ToolsBridge.scan.files || []
                delegate: Text { required property var modelData; Layout.fillWidth: true; elide: Text.ElideMiddle
                                 text: modelData.name + (modelData.error !== "" ? "  -  " + modelData.error : "")
                                 font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.text }
            }
            RowLayout {
                GlassButton { objectName: "scanStart"; text: qsTr("Choose folder..."); iconName: "folder"; visible: !ToolsBridge.scan.running; onClicked: scanDialog.open() }
                GlassButton { text: qsTr("Stop"); variant: "tonal"; iconName: "close"; visible: ToolsBridge.scan.running; onClicked: ToolsBridge.cancelIntegrity() }
            }
        }
    }

    // ---- subscriptions ----
    SectionHeader { section: qsTr("Subscriptions") }
    RowLayout {
        Layout.fillWidth: true; spacing: 10
        TextField {
            id: subField; objectName: "subField"
            Layout.fillWidth: true; implicitHeight: 52
            placeholderText: qsTr("Channel or playlist link")
            font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody; color: Theme.text; placeholderTextColor: Theme.textMuted
            leftPadding: 20; rightPadding: 20
            Accessible.name: qsTr("Channel or playlist link")
            background: Rectangle { radius: height / 2; color: Theme.surfaceContainer; border.width: subField.activeFocus ? 2 : 0; border.color: Theme.primary }
            onAccepted: if (ToolsBridge.addSubscription(text)) clear()
        }
        GlassButton { text: qsTr("Follow"); iconName: "add"; enabled: subField.text.length > 0
                      onClicked: if (ToolsBridge.addSubscription(subField.text)) subField.clear() }
    }
    Repeater {
        id: subRepeater
        model: ToolsBridge.subscriptions
        delegate: ListRow {
            required property var modelData
            required property int index
            Layout.fillWidth: true; chevron: false; iconName: "cloud"; implicitHeight: 76
            position: subRepeater.count === 1 ? "single" : index === 0 ? "first" : index === subRepeater.count - 1 ? "last" : "middle"
            title: modelData.name
            subtitle: modelData.status
            onClicked: subEditor.openFor(modelData.id)
            Row { spacing: 4
                CircleButton { diameter: 40; iconName: "search"; visible: modelData.pending > 0; tooltip: qsTr("Review new items"); onClicked: ToolsBridge.reviewPending(modelData.id) }
                CircleButton { diameter: 40; iconName: "download"; visible: modelData.pending > 0; tooltip: qsTr("Queue new items"); onClicked: ToolsBridge.queuePending(modelData.id) }
                CircleButton { diameter: 40; iconName: "refresh"; tooltip: qsTr("Check now"); onClicked: ToolsBridge.checkSubscription(modelData.id) }
                Switch { checked: modelData.enabled; onToggled: ToolsBridge.toggleSubscription(modelData.id); Accessible.name: qsTr("Enabled") }
                CircleButton { diameter: 40; iconName: "trash"; tooltip: qsTr("Unfollow"); onClicked: ToolsBridge.removeSubscription(modelData.id) }
            }
        }
    }
    Text { Layout.fillWidth: true; visible: subRepeater.count === 0; wrapMode: Text.Wrap; leftPadding: 8; color: Theme.textMuted
           font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
           text: qsTr("Follow a channel or playlist. The first check only notes what is already there; new uploads are checked in the background and either wait for review or queue automatically. Click a subscription to edit it.") }
    SubscriptionEditor { id: subEditor }
    InsightsSections { Layout.fillWidth: true }
}

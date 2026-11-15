import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Edits one subscription: name, check interval, what to do with new items, keyword and length filters.
Popup {
    id: root
    objectName: "subscriptionEditor"
    property string subId: ""
    property var d: ({})
    function openFor(id) { subId = id; d = ToolsBridge.subscriptionDetail(id); open() }
    Connections { target: ToolsBridge; function onChanged() { if (root.visible) root.d = ToolsBridge.subscriptionDetail(root.subId) } }
    modal: true; focus: true; anchors.centerIn: Overlay.overlay
    width: Math.min(560, Overlay.overlay ? Overlay.overlay.width - 32 : 560); padding: 22
    background: Rectangle { radius: 28; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }
    component Lbl: Text { color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12) }
    contentItem: ColumnLayout {
        spacing: 10
        Text { text: qsTr("Subscription"); color: Theme.text; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(20); font.weight: Font.Bold }
        Lbl { Layout.fillWidth: true; wrapMode: Text.Wrap; text: root.d.url || "" }
        Lbl { Layout.fillWidth: true; wrapMode: Text.Wrap; objectName: "subStatus"; text: root.d.status || "" }
        Lbl { text: qsTr("Name") }
        TextInputField { objectName: "subName"; Layout.fillWidth: true; text: root.d.name || ""
                         onCommitted: (t) => ToolsBridge.updateSubscription(root.subId, "name", t) }
        RowLayout { spacing: 12
            Lbl { text: qsTr("Check every (hours)") }
            StepperField { objectName: "subInterval"; label: qsTr("hours"); from: 1; to: 168; value: root.d.interval || 6
                           onPicked: (v) => ToolsBridge.updateSubscription(root.subId, "interval_hours", v) } }
        Lbl { text: qsTr("When something new appears") }
        ChoiceBox { objectName: "subMode"; Layout.fillWidth: true; value: root.d.mode || "notify"
                    choices: [ { label: qsTr("Tell me, let me review"), value: "notify" }, { label: qsTr("Queue automatically"), value: "queue" } ]
                    onPicked: (v) => ToolsBridge.updateSubscription(root.subId, "mode", v) }
        Lbl { text: qsTr("Only titles containing (comma separated)") }
        TextInputField { objectName: "subInclude"; Layout.fillWidth: true; text: root.d.include || ""
                         onCommitted: (t) => ToolsBridge.updateSubscription(root.subId, "include", t) }
        Lbl { text: qsTr("Skip titles containing") }
        TextInputField { objectName: "subExclude"; Layout.fillWidth: true; text: root.d.exclude || ""
                         onCommitted: (t) => ToolsBridge.updateSubscription(root.subId, "exclude", t) }
        RowLayout { spacing: 12
            Lbl { text: qsTr("Min minutes") }
            StepperField { label: qsTr("minimum minutes"); from: 0; to: 600; step: 5; value: root.d.minMinutes || 0
                           onPicked: (v) => ToolsBridge.updateSubscription(root.subId, "min_minutes", v) }
            Lbl { text: qsTr("Max") }
            StepperField { label: qsTr("maximum minutes"); from: 0; to: 600; step: 5; value: root.d.maxMinutes || 0
                           onPicked: (v) => ToolsBridge.updateSubscription(root.subId, "max_minutes", v) } }
        RowLayout { spacing: 12
            Lbl { text: qsTr("Grab the latest on first check") }
            StepperField { label: qsTr("backfill"); from: 0; to: 50; value: root.d.backfill || 0
                           onPicked: (v) => ToolsBridge.updateSubscription(root.subId, "backfill", v) } }
        RowLayout { Layout.alignment: Qt.AlignRight; spacing: 8
            GlassButton { text: qsTr("Check now"); variant: "tonal"; onClicked: ToolsBridge.checkSubscription(root.subId) }
            GlassButton { text: qsTr("Done"); onClicked: root.close() } }
    }
}

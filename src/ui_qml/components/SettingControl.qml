import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import MDU.Bridge
import "../theme"

// The right control for one setting `spec` ({kind, choices, min, max, step, placeholder, ...}).
// Reads `value`, reports user edits through edited(value). Used by the Settings page and by every editor dialog.
Item {
    id: root
    property var spec: ({})
    property var value: null
    property color fieldFill: Theme.surfaceContainer
    property bool fill: false          // stretch text boxes to the available width (editor dialogs)
    property bool wide: ["multiline", "color", "multi"].indexOf(spec.kind) >= 0
    signal edited(var value)
    implicitWidth: ld.item ? ld.item.implicitWidth : 0
    implicitHeight: ld.item ? ld.item.implicitHeight : 0

    FolderDialog { id: folderDialog; onAccepted: root.edited(EditorBridge.localPath(selectedFolder.toString())) }
    FileDialog { id: fileDialog; onAccepted: root.edited(EditorBridge.localPath(selectedFile.toString())) }

    Loader {
        id: ld
        active: root.visible
        width: root.wide || root.fill ? root.width : implicitWidth
        sourceComponent: {
            switch (root.spec.kind) {
            case "bool": return boolC
            case "enum": return enumC
            case "int": return intC
            case "text": return textC
            case "multiline": return multiC
            case "folder": case "file": return pathC
            case "color": return colorC
            case "multi": return multiC2
            }
            return textC
        }
    }

    Component { id: boolC
        Switch { objectName: "ctlSwitch"; checked: !!root.value; onToggled: root.edited(checked)
                 Accessible.name: root.spec.label || "" } }
    Component { id: enumC
        ChoiceBox { objectName: "ctlChoice"; choices: root.spec.choices || []; value: root.value; onPicked: (v) => root.edited(v)
                    Accessible.name: root.spec.label || "" } }
    Component { id: intC
        StepperField { objectName: "ctlStepper"; value: Number(root.value || 0); from: root.spec.min !== undefined ? root.spec.min : 0
                       to: root.spec.max !== undefined ? root.spec.max : 999999; step: root.spec.step || 1
                       label: root.spec.label || ""; onPicked: (v) => root.edited(v) } }
    Component { id: textC
        TextInputField { objectName: "ctlText"; width: root.fill ? ld.width : 260; text: root.value === null || root.value === undefined ? "" : String(root.value)
                         placeholder: root.spec.placeholder || ""; label: root.spec.label || ""; fill: root.fieldFill
                         onCommitted: (t) => root.edited(t) } }
    Component { id: multiC
        TextInputField { objectName: "ctlMultiline"; multiline: true; monospace: true; text: root.value === null || root.value === undefined ? "" : String(root.value)
                         placeholder: root.spec.placeholder || ""; label: root.spec.label || ""
                         onCommitted: (t) => root.edited(t) } }
    Component { id: pathC
        RowLayout { spacing: 8
            Text { objectName: "ctlPath"; Layout.maximumWidth: 260; elide: Text.ElideMiddle; text: root.value || qsTr("Not set")
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: root.value ? Theme.text : Theme.textMuted }
            GlassButton { variant: "tonal"; text: root.spec.kind === "folder" ? qsTr("Choose folder") : qsTr("Choose file")
                          onClicked: root.spec.kind === "folder" ? folderDialog.open() : fileDialog.open() }
            GlassButton { visible: !!root.value; variant: "text"; text: qsTr("Clear"); onClicked: root.edited("") }
        } }
    Component { id: colorC
        ColumnLayout { spacing: 10
            Flow { Layout.fillWidth: true; spacing: 8
                Repeater {
                    model: ["#A8503F", "#B3261E", "#C2185B", "#7B3FA0", "#4A5DC4", "#0B6BCB", "#00838F", "#2E7D32", "#8A6D00", "#E65100"]
                    delegate: Rectangle {
                        required property string modelData
                        width: 36; height: 36; radius: 18; color: modelData
                        border.width: String(root.value).toUpperCase() === modelData ? 3 : 0; border.color: Theme.text
                        Accessible.role: Accessible.Button; Accessible.name: modelData
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.edited(parent.modelData) }
                    } } }
            TextInputField { Layout.preferredWidth: 180; fill: root.fieldFill; text: root.value || ""; placeholder: "#RRGGBB"; label: root.spec.label || ""
                             onCommitted: (t) => root.edited(t) }
        } }
    Component { id: multiC2
        Flow { spacing: 8
            Repeater {
                model: root.spec.choices || []
                delegate: CheckBox {
                    required property var modelData
                    text: modelData.label
                    checked: (root.value || []).indexOf(modelData.value) >= 0
                    font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)
                    palette.windowText: Theme.text
                    onToggled: {
                        var cur = (root.value || []).slice()
                        var i = cur.indexOf(modelData.value)
                        if (checked && i < 0) cur.push(modelData.value)
                        if (!checked && i >= 0) cur.splice(i, 1)
                        root.edited(cur)
                    }
                } }
        } }
}

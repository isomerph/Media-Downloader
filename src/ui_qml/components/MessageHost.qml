import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Shows the message boxes Python asks for through DialogBridge (confirmations, notices, one-line prompts).
// Requests queue up, so two quick calls never lose one.
Popup {
    id: root
    objectName: "messageHost"
    property var spec: ({ buttons: [] })
    property var pending: []
    property bool answered: false
    modal: true; focus: true
    closePolicy: Popup.CloseOnEscape
    anchors.centerIn: Overlay.overlay
    width: Math.min(480, (parent ? parent.width : 480) - 48)
    padding: 0
    enter: Transition { ParallelAnimation {
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.durMedium }
        NumberAnimation { property: "scale"; from: 0.92; to: 1; duration: Theme.durMedium; easing.type: Theme.easeSpring } } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.durFast } }
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.5) }
    background: Rectangle { radius: Theme.radiusXl; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }

    function show(s) {
        if (visible || opened) { pending = pending.concat([s]); return }
        spec = s; answered = false
        choice.chosen = s.choices && s.choices.length ? s.choices[0].value : ""
        input.text = s.value || ""
        open()
    }
    function answer(button) {
        if (answered) return
        answered = true
        var value = spec.kind === "input" ? input.text : (spec.choices && spec.choices.length ? String(choice.chosen) : "")
        DialogBridge.answer(spec.token, button, value)
        close()
    }
    onClosed: {
        if (!answered) { answered = true; DialogBridge.answer(spec.token, "", "") }
        if (pending.length) { var n = pending[0]; pending = pending.slice(1); show(n) }
    }
    Connections { target: DialogBridge; function onRequested(s) { root.show(s) } }

    contentItem: ColumnLayout {
        spacing: 14
        Text { Layout.fillWidth: true; Layout.margins: 24; Layout.bottomMargin: 0; text: root.spec.title || ""; wrapMode: Text.Wrap
               objectName: "messageTitle"; font.family: Theme.fontFamily; font.pixelSize: Theme.sizeHeadline - 2; font.weight: Font.DemiBold
               color: root.spec.kind === "error" ? Theme.danger : Theme.text; Accessible.role: Accessible.Heading }
        Text { Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; visible: text !== ""; text: root.spec.text || ""; wrapMode: Text.Wrap
               objectName: "messageText"; font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody; color: Theme.textMuted; textFormat: Text.PlainText }
        Text { Layout.leftMargin: 24; visible: root.spec.kind === "input"; text: root.spec.inputLabel || ""; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted }
        TextInputField { id: input; objectName: "messageInput"; Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24
                         visible: root.spec.kind === "input"; label: root.spec.inputLabel || ""
                         onCommitted: (t) => { text = t } }
        ChoiceBox { id: choice; objectName: "messageChoice"; Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24
                    visible: !!(root.spec.choices && root.spec.choices.length); choices: root.spec.choices || []
                    property var chosen: ""
                    value: chosen; onPicked: (v) => chosen = v }
        RowLayout { Layout.alignment: Qt.AlignRight; Layout.margins: 24; Layout.topMargin: 4; spacing: 8
            Repeater { model: root.spec.buttons
                delegate: GlassButton {
                    required property string modelData
                    required property int index
                    objectName: "messageButton" + index
                    readonly property bool primary: index === root.spec.buttons.length - 1
                    variant: primary ? "filled" : "text"
                    text: modelData
                    onClicked: root.answer(modelData)
                } } }
    }
}

import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Pill text box (or a rounded multi-line box). `committed(text)` fires when editing finishes.
FocusScope {
    id: root
    property string text: ""
    property string placeholder: ""
    property string label: ""
    property bool multiline: false
    property bool monospace: false
    property color fill: Theme.surfaceContainer
    signal committed(string text)
    implicitHeight: multiline ? 120 : 44
    implicitWidth: 220
    readonly property Item input: ld.item
    Rectangle {
        anchors.fill: parent; radius: root.multiline ? 20 : height / 2
        color: root.fill; opacity: root.enabled ? 1 : 0.5
        border.width: root.activeFocus ? 2 : 0; border.color: Theme.primary
    }
    Loader {
        id: ld
        anchors.fill: parent
        sourceComponent: root.multiline ? multi : single
    }
    Component {
        id: single
        TextField {
            objectName: "fieldInput"
            text: root.text; placeholderText: root.placeholder
            leftPadding: 18; rightPadding: 18; background: null
            font.family: root.monospace ? Theme.monoFamily : Theme.fontFamily; font.pixelSize: Theme.sizeBody
            color: Theme.text; placeholderTextColor: Theme.textMuted; selectByMouse: true
            enabled: root.enabled
            Accessible.name: root.label || root.placeholder
            onTextChanged: if (activeFocus) root.text = text
            onEditingFinished: root.committed(text)
        }
    }
    Component {
        id: multi
        ScrollView {
            clip: true
            TextArea {
                objectName: "fieldInput"
                text: root.text; placeholderText: root.placeholder
                leftPadding: 18; rightPadding: 18; topPadding: 12; bottomPadding: 12; background: null
                font.family: root.monospace ? Theme.monoFamily : Theme.fontFamily; font.pixelSize: Theme.sizeBody
                color: Theme.text; placeholderTextColor: Theme.textMuted; selectByMouse: true; wrapMode: TextEdit.Wrap
                enabled: root.enabled
                Accessible.name: root.label || root.placeholder
                onTextChanged: if (activeFocus) root.text = text
                onActiveFocusChanged: if (!activeFocus) root.committed(text)
            }
        }
    }
}

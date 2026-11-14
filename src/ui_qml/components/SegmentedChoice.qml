import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Single-choice pill group. model: [{label, value}]; emits `activated(value)`.
Item {
    id: root
    property var model: []
    property string current: ""
    property string label: ""
    signal activated(string value)
    implicitHeight: 44
    implicitWidth: row.implicitWidth
    Accessible.role: Accessible.RadioButton
    Accessible.name: label

    Rectangle { anchors.fill: parent; radius: height / 2; color: Theme.surfaceContainer }
    Row {
        id: row
        height: parent.height
        Repeater {
            model: root.model
            delegate: AbstractButton {
                required property var modelData
                readonly property bool on: modelData.value === root.current
                height: root.height
                width: Math.max(72, lbl.implicitWidth + 32)
                focusPolicy: Qt.StrongFocus
                Accessible.role: Accessible.RadioButton
                Accessible.name: modelData.label
                Accessible.checked: on
                onClicked: root.activated(modelData.value)
                background: Rectangle {
                    anchors.margins: 3
                    anchors.fill: parent
                    radius: height / 2
                    color: Theme.secondaryContainer
                    opacity: on ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: Theme.durFast } }
                    border.width: visualFocus ? 2 : 0
                    border.color: Theme.text
                }
                contentItem: Text {
                    id: lbl
                    text: modelData.label
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody; font.weight: Font.Medium
                    color: on ? Theme.fgSecondaryContainer : Theme.textMuted
                }
            }
        }
    }
}

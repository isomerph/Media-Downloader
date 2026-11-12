import QtQuick
import QtQuick.Controls.Basic
import "../theme"

TextField {
    id: root
    implicitHeight: 48
    leftPadding: 48
    rightPadding: 16
    placeholderText: qsTr("Search")
    font.family: Theme.fontFamily
    font.pixelSize: Theme.sizeBody
    color: Theme.text
    placeholderTextColor: Theme.textMuted
    selectionColor: Theme.primaryContainer
    selectedTextColor: Theme.fgPrimaryContainer
    verticalAlignment: TextInput.AlignVCenter
    Accessible.role: Accessible.EditableText
    Accessible.name: placeholderText

    background: Rectangle {
        radius: height / 2
        color: Theme.surfaceHigh
        border.width: root.activeFocus ? 2 : 0
        border.color: Theme.primary
        Icon { x: 16; anchors.verticalCenter: parent.verticalCenter; name: "search"; size: 20; color: Theme.textMuted }
    }
}

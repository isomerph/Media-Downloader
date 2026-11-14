import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Quick-access tile: gradient card with an icon, a label and a caption.
AbstractButton {
    id: root
    property string title: ""
    property string caption: ""
    property string iconName: ""
    property color from: Theme.primaryContainer
    property color to: Theme.secondaryContainer
    implicitWidth: 168; implicitHeight: 132
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.Button
    Accessible.name: title + (caption ? ", " + caption : "")
    scale: down ? 0.95 : (hovered ? 1.02 : 1)
    Behavior on scale { NumberAnimation { duration: Theme.durMedium; easing.type: Easing.OutBack } }
    background: Rectangle {
        radius: 28
        gradient: Gradient { orientation: Gradient.Vertical
            GradientStop { position: 0; color: root.from } GradientStop { position: 1; color: root.to } }
        border.width: root.visualFocus ? 2 : 0; border.color: Theme.primary
    }
    contentItem: Item {
        Icon { x: 18; y: 16; name: root.iconName; size: 28; color: Theme.fgPrimaryContainer }
        Column { x: 18; anchors.bottom: parent.bottom; anchors.bottomMargin: 16; width: parent.width - 36; spacing: 2
            Text { width: parent.width; text: root.title; elide: Text.ElideRight
                   font.family: Theme.displayFamily; font.pixelSize: Theme.fs(17); font.weight: Font.Bold; color: Theme.fgPrimaryContainer }
            Text { width: parent.width; text: root.caption; elide: Text.ElideRight
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.fgPrimaryContainer; opacity: 0.75 } }
    }
}

import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Round icon-only button. `tooltip` doubles as the accessible name.
Button {
    id: root
    property string iconName: ""
    property string tooltip: ""
    property bool selected: false
    implicitWidth: 44
    implicitHeight: 44
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.Button
    Accessible.name: tooltip
    Accessible.onPressAction: clicked()
    ToolTip.visible: hovered && tooltip !== ""
    ToolTip.text: tooltip
    ToolTip.delay: 500

    background: Rectangle {
        radius: root.down ? 12 : width / 2
        color: root.selected ? Theme.secondaryContainer : "transparent"
        Behavior on radius { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeSpring } }
        Rectangle {
            anchors.fill: parent; radius: parent.radius; color: Theme.text
            opacity: root.down ? 0.14 : root.hovered ? 0.08 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.durFast } }
        }
        Rectangle {
            anchors.fill: parent; anchors.margins: -3; radius: parent.radius + 3
            color: "transparent"; border.width: 2; border.color: Theme.primary; visible: root.visualFocus
        }
    }
    contentItem: Item {
        Icon { anchors.centerIn: parent; name: root.iconName; size: 22
               color: root.selected ? Theme.fgSecondaryContainer : Theme.textMuted }
    }
}

import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Navigation-rail destination: icon inside a pill that springs wider when selected, label underneath.
AbstractButton {
    id: root
    property string iconName: ""
    property bool current: false
    implicitWidth: 80
    implicitHeight: 72
    focusPolicy: Qt.StrongFocus
    checkable: false
    Accessible.role: Accessible.PageTab
    Accessible.name: text
    Accessible.selected: current
    Accessible.onPressAction: clicked()

    background: Item {
        Rectangle {
            id: pill
            anchors.horizontalCenter: parent.horizontalCenter
            y: 6
            height: 32
            width: root.current ? 64 : 40
            radius: height / 2
            color: root.current ? Theme.secondaryContainer : "transparent"
            Behavior on width { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeSpring } }
            Behavior on color { ColorAnimation { duration: Theme.durFast } }
            Rectangle {
                anchors.fill: parent; radius: parent.radius; color: Theme.text
                opacity: root.down ? 0.14 : root.hovered ? 0.08 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.durFast } }
            }
        }
        Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter; y: 3
            width: 72; height: 38; radius: 19
            color: "transparent"; border.width: 2; border.color: Theme.primary; visible: root.visualFocus
        }
    }
    contentItem: Item {
        Icon {
            x: (root.width - width) / 2; y: 10
            name: root.iconName; size: 22
            color: root.current ? Theme.fgSecondaryContainer : Theme.textMuted
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            y: 44
            text: root.text
            font.family: Theme.fontFamily; font.pixelSize: Theme.sizeLabel
            font.weight: root.current ? Font.DemiBold : Font.Normal
            color: root.current ? Theme.text : Theme.textMuted
        }
    }
}

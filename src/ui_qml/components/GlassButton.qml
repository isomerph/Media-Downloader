import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Pill button. variant: "filled" | "tonal" | "outline" | "text".
// The corners morph from pill to a tighter shape while pressed.
Button {
    id: root
    property string variant: "filled"
    property string iconName: ""
    readonly property color fill: variant === "filled" ? Theme.primary
        : variant === "tonal" ? Theme.secondaryContainer : "transparent"
    readonly property color content: variant === "filled" ? Theme.fgPrimary
        : variant === "tonal" ? Theme.fgSecondaryContainer : Theme.primary

    implicitHeight: 44
    implicitWidth: Math.max(88, row.implicitWidth + 40)
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.Button
    Accessible.name: text
    Accessible.onPressAction: clicked()

    scale: down && !Theme.reducedMotion ? 0.97 : 1
    Behavior on scale { NumberAnimation { duration: Theme.durFast; easing.type: Theme.easeSpring } }

    background: Rectangle {
        radius: root.down ? 14 : height / 2
        color: root.enabled ? root.fill : Theme.surfaceHigh
        border.width: root.variant === "outline" ? 1 : 0
        border.color: Theme.outline
        Behavior on radius { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeSpring } }
        Rectangle {   // state layer
            anchors.fill: parent; radius: parent.radius
            color: root.content
            opacity: !root.enabled ? 0 : root.down ? 0.14 : root.hovered ? 0.08 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.durFast } }
        }
        Rectangle {   // focus ring
            anchors.fill: parent; anchors.margins: -3; radius: parent.radius + 3
            color: "transparent"; border.width: 2; border.color: Theme.primary
            visible: root.visualFocus
        }
    }
    contentItem: Item {
      implicitWidth: row.implicitWidth; implicitHeight: row.implicitHeight
      Row {
        id: row
        spacing: 8
        anchors.centerIn: parent
        Icon { visible: root.iconName !== ""; name: root.iconName; size: 18
               color: root.enabled ? root.content : Theme.textMuted; anchors.verticalCenter: parent.verticalCenter }
        Text {
            text: root.text
            color: root.enabled ? root.content : Theme.textMuted
            font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody; font.weight: Font.Medium
            anchors.verticalCenter: parent.verticalCenter
        }
      }
    }
}

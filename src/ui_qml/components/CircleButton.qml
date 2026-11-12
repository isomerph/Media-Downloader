import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Round button. tone: "tonal" (default) | "filled" | "glass". Always give it a `tooltip`: it is the accessible name.
Button {
    id: root
    property string iconName: ""
    property string tooltip: ""
    property string tone: "tonal"
    property int diameter: 48
    implicitWidth: diameter; implicitHeight: diameter
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.Button
    Accessible.name: tooltip
    Accessible.onPressAction: clicked()
    ToolTip.visible: hovered && tooltip !== ""
    ToolTip.text: tooltip
    ToolTip.delay: 500
    scale: down ? 0.9 : 1
    Behavior on scale { NumberAnimation { duration: Theme.durFast; easing.type: Easing.OutBack } }
    background: Rectangle {
        radius: width / 2
        color: root.tone === "filled" ? Theme.primary : root.tone === "glass" ? "transparent" : Theme.secondaryContainer
        opacity: root.enabled ? 1 : 0.4
        border.width: root.visualFocus ? 2 : 0; border.color: Theme.text
        Rectangle { anchors.fill: parent; radius: parent.radius; color: Theme.text; opacity: root.hovered ? 0.08 : 0
                    Behavior on opacity { NumberAnimation { duration: Theme.durFast } } }
    }
    contentItem: Item {
        Icon { anchors.centerIn: parent; name: root.iconName; size: Math.round(root.diameter * 0.46)
               color: root.tone === "filled" ? Theme.fgPrimary : Theme.fgSecondaryContainer }
    }
}

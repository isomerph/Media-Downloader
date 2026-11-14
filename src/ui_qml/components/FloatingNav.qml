import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Vertical liquid-glass navigation pill. The selection indicator is a glass blob that travels to the
// chosen item on a spring (instant when motion is reduced).
GlassSurface {
    id: root
    property int currentIndex: 0
    signal destinationSelected(int index)
    readonly property var destinations: [
        { text: qsTr("Download"), icon: "download" },
        { text: qsTr("Queue"),    icon: "queue" },
        { text: qsTr("History"),  icon: "history" },
        { text: qsTr("Tools"),    icon: "tools" },
        { text: qsTr("Settings"), icon: "settings" }
    ]
    readonly property int itemH: 62
    readonly property int pad: 8
    cornerRadius: width / 2
    width: Theme.navWidth
    height: destinations.length * itemH + pad * 2
    Accessible.role: Accessible.PageTabList
    Accessible.name: qsTr("Main navigation")

    // moving selection indicator
    Rectangle {
        id: indicator
        x: root.pad; width: root.width - root.pad * 2; radius: width / 2
        y: root.pad + root.currentIndex * root.itemH
        height: root.itemH
        color: Theme.secondaryContainer
        border.width: 1; border.color: Qt.rgba(1, 1, 1, Theme.dark ? 0.18 : 0.5)
        Behavior on y { enabled: !Theme.reducedMotion; SpringAnimation { spring: 4.5; damping: 0.28; epsilon: 0.25 } }
        // slight stretch while travelling
        scale: 1
        Rectangle { anchors.fill: parent; radius: parent.radius
            gradient: Gradient { GradientStop { position: 0; color: Qt.rgba(1,1,1,0.14) } GradientStop { position: 0.6; color: "transparent" } } }
    }
    Column {
        x: root.pad; y: root.pad; width: root.width - root.pad * 2
        Repeater {
            model: root.destinations
            delegate: AbstractButton {
                required property var modelData
                required property int index
                readonly property bool on: index === root.currentIndex
                objectName: "nav" + index
                width: parent.width; height: root.itemH
                focusPolicy: Qt.StrongFocus
                Accessible.role: Accessible.PageTab
                Accessible.name: modelData.text
                Accessible.selected: on
                Accessible.onPressAction: clicked()
                onClicked: root.destinationSelected(index)
                scale: down ? 0.92 : 1
                Behavior on scale { NumberAnimation { duration: Theme.durFast; easing.type: Easing.OutBack } }
                background: Rectangle { color: "transparent"; radius: width / 2
                    border.width: parent.visualFocus ? 2 : 0; border.color: Theme.primary }
                contentItem: Item {
                    Column {
                        anchors.centerIn: parent; spacing: 3
                        Icon { anchors.horizontalCenter: parent.horizontalCenter; name: modelData.icon; size: 24
                               color: on ? Theme.fgSecondaryContainer : Theme.textMuted }
                        Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.text
                               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(10); font.weight: on ? Font.DemiBold : Font.Medium
                               color: on ? Theme.fgSecondaryContainer : Theme.textMuted }
                    }
                }
            }
        }
    }
}

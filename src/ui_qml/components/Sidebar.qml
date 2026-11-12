import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Navigation rail: logo, five destinations, theme + effects controls at the bottom.
Rectangle {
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

    implicitWidth: 96
    color: Theme.surface
    Accessible.role: Accessible.PageTabList
    Accessible.name: qsTr("Main navigation")

    Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.outlineVariant; opacity: 0.6 }

    ColumnLayout {
        anchors.fill: parent
        anchors.topMargin: Theme.spaceXl
        anchors.bottomMargin: Theme.spaceLg
        spacing: Theme.spaceXs

        Rectangle {                         // logo mark
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: 48; Layout.preferredHeight: 48
            radius: 16
            color: Theme.primaryContainer
            Icon { anchors.centerIn: parent; name: "download"; size: 26; color: Theme.fgPrimaryContainer }
            Accessible.name: qsTr("Media Downloader Ultra")
        }
        Item { Layout.preferredHeight: Theme.spaceXl }

        Repeater {
            model: root.destinations
            delegate: NavigationItem {
                required property int index
                required property var modelData
                Layout.alignment: Qt.AlignHCenter
                text: modelData.text
                iconName: modelData.icon
                current: root.currentIndex === index
                onClicked: root.destinationSelected(index)
            }
        }
        Item { Layout.fillHeight: true }

        IconButton {
            Layout.alignment: Qt.AlignHCenter
            iconName: Theme.dark ? "sun" : "moon"
            tooltip: Theme.dark ? qsTr("Switch to light theme") : qsTr("Switch to dark theme")
            onClicked: ThemeBridge.toggleTheme()
        }
    }
}

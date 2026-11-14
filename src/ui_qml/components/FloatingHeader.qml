import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Big bold page title on the left, a glass cluster of round buttons on the right.
Item {
    id: root
    property string title: ""
    property Item blurSource: null
    signal searchRequested()
    signal menuRequested(Item anchor)
    implicitHeight: Theme.headerHeight

    Text {
        id: heading
        anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
        text: root.title
        font.family: Theme.displayFamily; font.pixelSize: Theme.fs(36); font.weight: Font.Black
        color: Theme.text
        Accessible.role: Accessible.Heading; Accessible.name: root.title
    }
    GlassSurface {
        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
        blurSource: root.blurSource
        height: 56; width: btns.implicitWidth + 16; cornerRadius: 28
        Row {
            id: btns
            anchors.centerIn: parent; spacing: 6
            CircleButton { diameter: 44; tone: "glass"; iconName: "search"; tooltip: qsTr("Jump to link field"); onClicked: root.searchRequested() }
            CircleButton { id: menuBtn; objectName: "menuButton"; diameter: 44; tone: "glass"; iconName: "more"; tooltip: qsTr("Menu"); onClicked: root.menuRequested(menuBtn) }
            CircleButton { objectName: "themeToggle"; diameter: 44; tone: "glass"; iconName: ThemeBridge.dark ? "sun" : "moon"
                           tooltip: ThemeBridge.dark ? qsTr("Switch to light theme") : qsTr("Switch to dark theme"); onClicked: ThemeBridge.toggleTheme() }
        }
    }
}

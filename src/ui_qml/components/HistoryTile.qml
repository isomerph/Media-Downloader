import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Library tile: thumbnail (or a tinted icon), title, details, favourite heart. Click = play.
AbstractButton {
    id: root
    property string title: ""
    property string subtitle: ""
    property string kind: "video"
    property string thumb: ""
    property bool favorite: false
    property bool watchLater: false
    property bool failed: false
    property bool fileMissing: false
    signal favoriteToggled()
    signal watchLaterToggled()
    signal folderRequested()
    signal copyRequested()
    signal removeRequested()
    signal contextRequested()
    implicitWidth: 200; implicitHeight: 220
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.Button
    Accessible.name: title + (favorite ? ", favourite" : "") + (fileMissing ? ", file missing" : "")
    scale: down ? 0.97 : 1
    Behavior on scale { NumberAnimation { duration: Theme.durFast } }
    background: Rectangle {
        radius: 28; color: Theme.surfaceContainer
        border.width: root.visualFocus ? 2 : 0; border.color: Theme.primary
        Rectangle { anchors.fill: parent; radius: 28; color: Theme.text; opacity: root.hovered ? 0.05 : 0
                    Behavior on opacity { NumberAnimation { duration: Theme.durFast } } }
    }
    TapHandler { acceptedButtons: Qt.RightButton; onTapped: root.contextRequested() }
    onPressAndHold: contextRequested()
    Keys.onMenuPressed: contextRequested()
    contentItem: Item {
        Rectangle {
            id: art
            x: 8; y: 8; width: parent.width - 16; height: parent.height - 84; radius: 22
            color: root.failed ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.18) : Theme.tertiaryContainer
            clip: true
            Image { anchors.fill: parent; source: root.thumb; fillMode: Image.PreserveAspectCrop; asynchronous: true
                    visible: root.thumb !== ""; opacity: root.fileMissing ? 0.4 : 1 }
            Icon { anchors.centerIn: parent; visible: root.thumb === ""; size: 40
                   name: root.failed ? "close" : root.kind === "audio" ? "music" : "video"
                   color: root.failed ? Theme.danger : Theme.fgTertiaryContainer }
            Rectangle {   // "file missing" badge
                visible: root.fileMissing; anchors.left: parent.left; anchors.bottom: parent.bottom; anchors.margins: 8
                radius: 10; height: 20; width: miss.implicitWidth + 14; color: Theme.surfaceHighest
                Text { id: miss; anchors.centerIn: parent; text: qsTr("File missing"); font.pixelSize: Theme.fs(10); font.family: Theme.fontFamily; color: Theme.text }
            }
        }
        Column {
            x: 14; y: art.y + art.height + 8; width: parent.width - 28; spacing: 2
            Text { width: parent.width; text: root.title; elide: Text.ElideRight; font.family: Theme.fontFamily
                   font.pixelSize: Theme.fs(14); font.weight: Font.DemiBold; color: Theme.text }
            Text { width: parent.width; text: root.subtitle; elide: Text.ElideRight; font.family: Theme.fontFamily
                   font.pixelSize: Theme.fs(11); color: Theme.textMuted }
        }
        CircleButton {
            id: heart
            x: parent.width - width - 14; y: 14; diameter: 36
            iconName: "heart"; tone: root.favorite ? "filled" : "glass"
            tooltip: root.favorite ? qsTr("Remove from favourites") : qsTr("Add to favourites")
            onClicked: root.favoriteToggled()
        }
    }
    // secondary actions: right click / long press
    TapHandler { acceptedButtons: Qt.RightButton; onTapped: actions.popup() }
    TapHandler { onLongPressed: actions.popup() }
    Menu {
        id: actions
        MenuItem { text: qsTr("Show in folder"); onTriggered: root.folderRequested() }
        MenuItem { text: qsTr("Copy path"); onTriggered: root.copyRequested() }
        MenuItem { text: root.watchLater ? qsTr("Remove from Watch later") : qsTr("Watch later"); onTriggered: root.watchLaterToggled() }
        MenuItem { text: qsTr("Remove from history"); onTriggered: root.removeRequested() }
    }
}

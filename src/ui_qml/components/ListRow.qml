import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

// Settings-style row: tinted rounded-square icon badge, title + subtitle, chevron (or a trailing control).
// `position` rounds the group: "single" | "first" | "middle" | "last".
AbstractButton {
    id: root
    property string title: ""
    property string subtitle: ""
    property string iconName: ""
    property string position: "single"
    property color badgeColor: Theme.tertiaryContainer
    property color badgeIcon: Theme.fgTertiaryContainer
    property bool chevron: true
    default property alias trailing: trail.data
    readonly property int big: 28
    readonly property int small: 8
    implicitHeight: 72
    implicitWidth: 320
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.Button
    Accessible.name: title + (subtitle ? ", " + subtitle : "")
    scale: down ? 0.985 : 1
    Behavior on scale { NumberAnimation { duration: Theme.durFast } }

    background: Rectangle {
        topLeftRadius: root.position === "first" || root.position === "single" ? root.big : root.small
        topRightRadius: topLeftRadius
        bottomLeftRadius: root.position === "last" || root.position === "single" ? root.big : root.small
        bottomRightRadius: bottomLeftRadius
        color: Theme.surfaceContainer
        border.width: root.visualFocus ? 2 : 0; border.color: Theme.primary
        Rectangle { anchors.fill: parent; radius: parent.topLeftRadius; color: Theme.text; opacity: root.hovered ? 0.05 : 0
                    Behavior on opacity { NumberAnimation { duration: Theme.durFast } } }
    }
    contentItem: RowLayout {
        spacing: 16
        anchors.leftMargin: 16; anchors.rightMargin: 16
        Rectangle { Layout.leftMargin: 16; Layout.preferredWidth: 44; Layout.preferredHeight: 44; radius: 14; color: root.badgeColor
                    visible: root.iconName !== ""
                    Icon { anchors.centerIn: parent; name: root.iconName; size: 22; color: root.badgeIcon } }
        ColumnLayout { Layout.fillWidth: true; spacing: 2
            Text { Layout.fillWidth: true; text: root.title; elide: Text.ElideRight
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(16); font.weight: Font.DemiBold; color: Theme.text }
            Text { Layout.fillWidth: true; visible: root.subtitle !== ""; text: root.subtitle; elide: Text.ElideRight
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted } }
        Row { id: trail; Layout.rightMargin: 4 }
        Icon { Layout.rightMargin: 16; visible: root.chevron; name: "chevron"; size: 22; color: Theme.textMuted }
    }
}

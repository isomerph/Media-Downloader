import QtQuick
import QtQuick.Layouts
import "../theme"

// Loading / empty / error state. kind: "empty" | "loading" | "error".
ColumnLayout {
    id: root
    property string kind: "empty"
    property string title: ""
    property string message: ""
    property string iconName: "info"
    property string actionText: ""
    signal action()
    spacing: 12
    Accessible.role: Accessible.StaticText
    Accessible.name: title + ". " + message

    Rectangle {
        Layout.alignment: Qt.AlignHCenter; width: 88; height: 88; radius: 30
        color: root.kind === "error" ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.18) : Theme.secondaryContainer
        Icon { anchors.centerIn: parent; name: root.iconName; size: 38; visible: root.kind !== "loading"
               color: root.kind === "error" ? Theme.danger : Theme.fgSecondaryContainer }
        Rectangle {   // loading: a quiet pulsing dot instead of a spinner
            id: dot; anchors.centerIn: parent; width: 20; height: 20; radius: 10; color: Theme.primary
            visible: root.kind === "loading"
            SequentialAnimation on scale { running: root.kind === "loading" && !Theme.reducedMotion && root.visible; loops: Animation.Infinite
                NumberAnimation { to: 1.5; duration: 600; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1.0; duration: 600; easing.type: Easing.InOutSine } }
        }
    }
    Text { Layout.alignment: Qt.AlignHCenter; text: root.title; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(20); font.weight: Font.Bold; color: Theme.text }
    Text { Layout.alignment: Qt.AlignHCenter; Layout.maximumWidth: 360; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
           text: root.message; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); color: Theme.textMuted }
    GlassButton { Layout.alignment: Qt.AlignHCenter; visible: root.actionText !== ""; text: root.actionText; variant: "tonal"; onClicked: root.action() }
}

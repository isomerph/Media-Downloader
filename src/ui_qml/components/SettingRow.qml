import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

// One setting as a rounded row: title + hint on the left, its control on the right (wide controls drop below).
Rectangle {
    id: root
    property var spec: ({})
    property var value: null
    property string position: "single"     // single | first | middle | last
    signal edited(var value)
    readonly property int big: 28
    readonly property int small: 8
    topLeftRadius: position === "first" || position === "single" ? big : small
    topRightRadius: topLeftRadius
    bottomLeftRadius: position === "last" || position === "single" ? big : small
    bottomRightRadius: bottomLeftRadius
    color: Theme.surfaceContainer
    implicitHeight: col.implicitHeight + 28
    Accessible.role: Accessible.Grouping
    Accessible.name: spec.label || ""

    ColumnLayout {
        id: col
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 20; rightMargin: 20 }
        spacing: 10
        RowLayout {
            Layout.fillWidth: true; spacing: 16
            ColumnLayout { Layout.fillWidth: true; spacing: 2
                Text { Layout.fillWidth: true; text: root.spec.label || ""; wrapMode: Text.Wrap
                       font.family: Theme.fontFamily; font.pixelSize: Theme.fs(16); font.weight: Font.DemiBold; color: Theme.text }
                Text { Layout.fillWidth: true; visible: !!root.spec.hint; text: root.spec.hint || ""; wrapMode: Text.Wrap
                       font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted } }
            SettingControl { id: inline; visible: !root.spec.wide && !ctl.wide; spec: root.spec; value: root.value
                             Layout.alignment: Qt.AlignVCenter; onEdited: (v) => root.edited(v) }
        }
        SettingControl { id: ctl; Layout.fillWidth: true; visible: wide; spec: root.spec; value: root.value
                         onEdited: (v) => root.edited(v) }
    }
}

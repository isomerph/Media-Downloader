import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Ctrl+K: type to filter every action, Enter runs the highlighted one.
Popup {
    id: root
    objectName: "commandPalette"
    modal: true; focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    anchors.centerIn: Overlay.overlay
    width: Math.min(560, (parent ? parent.width : 560) - 48); height: Math.min(460, (parent ? parent.height : 460) - 48)
    padding: 12
    readonly property var shown: {
        var q = field.text.toLowerCase(), all = AppBridge.commands
        return all.filter(function (c) { return q === "" || c.title.toLowerCase().indexOf(q) >= 0 })
    }
    function openPalette() { field.clear(); list.currentIndex = 0; open(); field.forceActiveFocus() }
    function runCurrent() {
        if (list.currentIndex < 0 || list.currentIndex >= shown.length) return
        var id = shown[list.currentIndex].id
        close()
        AppBridge.run(id)
    }
    background: Rectangle { radius: Theme.radiusXl; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.45) }
    contentItem: ColumnLayout {
        spacing: 8
        SearchField { id: field; objectName: "paletteField"; Layout.fillWidth: true; placeholderText: qsTr("Type a command…")
                      Keys.onDownPressed: list.currentIndex = Math.min(list.currentIndex + 1, root.shown.length - 1)
                      Keys.onUpPressed: list.currentIndex = Math.max(list.currentIndex - 1, 0)
                      onAccepted: root.runCurrent(); onTextChanged: list.currentIndex = 0 }
        ListView {
            id: list; objectName: "paletteList"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            model: root.shown; currentIndex: 0; boundsBehavior: Flickable.StopAtBounds
            delegate: Rectangle {
                required property var modelData
                required property int index
                width: ListView.view.width; height: 40; radius: 12
                color: ListView.isCurrentItem ? Theme.primaryContainer : "transparent"
                RowLayout { anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12
                    Text { Layout.fillWidth: true; text: modelData.title; color: Theme.text; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14) }
                    Text { text: modelData.hint; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12) } }
                MouseArea { anchors.fill: parent; onClicked: { list.currentIndex = index; root.runCurrent() } }
            }
        }
    }
}

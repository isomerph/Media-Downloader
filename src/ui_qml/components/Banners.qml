import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Persistent notices: queue held, completion-action countdown, low disk space.
Column {
    id: root
    spacing: 8
    readonly property int shown: (EngineBridge.queuePaused ? 1 : 0) + (EngineBridge.completionText !== "" ? 1 : 0)
                                 + (EngineBridge.lowDiskText !== "" ? 1 : 0)
    visible: shown > 0
    component Bar: Rectangle {
        property string text: ""
        property string action: ""
        signal acted()
        property string tone: "info"
        width: root.width; height: 48; radius: 16
        color: tone === "warning" ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.25) : Theme.secondaryContainer
        RowLayout { anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 8; spacing: 8
            Text { Layout.fillWidth: true; text: parent.parent.text; elide: Text.ElideRight; color: Theme.text
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); Accessible.role: Accessible.StaticText }
            GlassButton { text: parent.parent.action; variant: "tonal"; onClicked: parent.parent.acted() } }
    }
    Bar { objectName: "bannerPaused"; visible: EngineBridge.queuePaused
          text: qsTr("The queue is paused. New downloads stay queued until you resume it."); action: qsTr("Resume all")
          onActed: EngineBridge.resumeAll() }
    Bar { objectName: "bannerCompletion"; visible: EngineBridge.completionText !== ""; text: EngineBridge.completionText
          action: qsTr("Cancel"); onActed: EngineBridge.cancelCompletion() }
    Bar { objectName: "bannerLowDisk"; visible: EngineBridge.lowDiskText !== ""; tone: "warning"; text: EngineBridge.lowDiskText
          action: qsTr("Dismiss"); onActed: EngineBridge.dismissLowDisk() }
}

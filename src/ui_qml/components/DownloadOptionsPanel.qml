import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Every per-download option (quality, files, subtitles, SponsorBlock, clip, retries, network, organisation...).
// Changes apply only to links added from this page; the saved settings are never touched.
GlassCard {
    id: root
    property bool expanded: false
    readonly property var eff: AnalyzeBridge.effective
    readonly property var ovr: AnalyzeBridge.overrides
    readonly property var specs: AnalyzeBridge.overrideSpecs
    readonly property var groups: {
        var order = [], seen = {}
        for (var i = 0; i < specs.length; i++) if (!seen[specs[i].group]) { seen[specs[i].group] = true; order.push(specs[i].group) }
        return order
    }
    function rowVisible(s) {
        if (s.show_if) {
            var v = eff[s.show_if.key]
            if (s.show_if.value !== undefined) { if (v !== s.show_if.value) return false }
            else if (s.show_if.not !== undefined) { if (v === s.show_if.not) return false }
            else if (!v) return false
        }
        return true
    }
    readonly property var visibleKeys: {
        var out = []
        for (var i = 0; i < specs.length; i++) if (rowVisible(specs[i])) out.push(specs[i].key)
        return out
    }
    Layout.fillWidth: true
    implicitHeight: col.implicitHeight + Theme.sp(32)

    ColumnLayout {
        id: col
        anchors.fill: parent; anchors.margins: Theme.sp(16); spacing: Theme.sp(10)
        RowLayout {
            Layout.fillWidth: true; spacing: 10
            Text { Layout.fillWidth: true; elide: Text.ElideRight
                   text: AnalyzeBridge.overrideCount > 0 ? qsTr("More options for these downloads (%1 changed)").arg(AnalyzeBridge.overrideCount)
                                                         : qsTr("More options for these downloads")
                   font.family: Theme.displayFamily; font.pixelSize: Theme.fs(15); font.weight: Font.Bold; color: Theme.text }
            GlassButton { objectName: "resetOverrides"; visible: AnalyzeBridge.overrideCount > 0; variant: "text"
                          text: qsTr("Reset all"); onClicked: AnalyzeBridge.resetOverrides() }
            GlassButton { objectName: "toggleOptions"; variant: "tonal"; text: root.expanded ? qsTr("Hide") : qsTr("Show")
                          onClicked: root.expanded = !root.expanded }
        }
        Text { Layout.fillWidth: true; wrapMode: Text.Wrap; visible: root.expanded
               text: qsTr("These apply only to links added from this page. Your saved settings stay as they are.")
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
        Repeater {
            model: root.expanded ? root.groups : []
            delegate: ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 4
                Text { text: modelData; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(13); font.weight: Font.Bold
                       color: Theme.primary; Layout.topMargin: 6 }
                Repeater {
                    model: root.specs.filter(function (s) { return s.group === modelData })
                    delegate: RowLayout {
                        required property var modelData
                        objectName: "ovr_" + modelData.key
                        Layout.fillWidth: true; spacing: 6
                        visible: root.rowVisible(modelData)
                        Layout.preferredHeight: visible ? implicitHeight : 0
                        SettingRow { Layout.fillWidth: true; spec: modelData; value: root.eff[modelData.key]
                                     onEdited: (v) => AnalyzeBridge.setOverride(modelData.key, v) }
                        IconButton { objectName: "reset_" + modelData.key; visible: root.ovr[modelData.key] !== undefined
                                     iconName: "undo"; Accessible.name: qsTr("Use the saved value")
                                     onClicked: AnalyzeBridge.resetOverride(modelData.key) }
                    }
                }
            }
        }
    }
}

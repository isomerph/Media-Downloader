import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// A handful of saved settings shown where they are used (the same values as on the Settings page).
ColumnLayout {
    id: root
    property var keys: []
    readonly property var vals: SettingsBridge.values
    readonly property var specs: SettingsBridge.specs.filter(function (s) { return root.keys.indexOf(s.key) >= 0 })
    function rowVisible(s) {
        if (s.show_if) {
            var v = vals[s.show_if.key]
            if (s.show_if.value !== undefined) { if (v !== s.show_if.value) return false }
            else if (s.show_if.not !== undefined) { if (v === s.show_if.not) return false }
            else if (!v) return false
        }
        return true
    }
    readonly property var visibleKeys: specs.filter(function (s) { return rowVisible(s) }).map(function (s) { return s.key })
    spacing: 4
    Repeater {
        model: root.specs
        delegate: SettingRow {
            required property var modelData
            Layout.fillWidth: true
            visible: root.rowVisible(modelData)
            Layout.preferredHeight: visible ? implicitHeight : 0
            spec: modelData; value: root.vals[modelData.key]
            onEdited: (v) => SettingsBridge.setValue(modelData.key, v)
        }
    }
}

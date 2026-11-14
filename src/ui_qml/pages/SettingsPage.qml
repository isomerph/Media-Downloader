import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../components"
import "../theme"

// Every saved setting of the classic Settings page, rendered from the Python registry (SettingsBridge.specs),
// plus the list editors (bandwidth, rules, profiles, ...) and the interface-only controls (effects, motion).
PageBase {
    id: page
    title: qsTr("Settings")
    function focusSearch() { sSearch.forceActiveFocus(); sSearch.selectAll() }
    function clearSearch() { if (sSearch.text.length) { sSearch.clear(); return true } return false }
    signal showDiagnostics()
    readonly property var vals: SettingsBridge.values
    readonly property bool advanced: vals.ui_level === "advanced"
    property string query: ""

    function visibleRow(s) {
        if (s.advanced && !advanced && query === "") return false
        if (s.show_if) {
            var v = vals[s.show_if.key]
            if (s.show_if.value !== undefined) { if (v !== s.show_if.value) return false }
            else if (s.show_if.not !== undefined) { if (v === s.show_if.not) return false }
            else if (!v) return false
        }
        if (query !== "") {
            var q = query.toLowerCase()
            return (s.label || "").toLowerCase().indexOf(q) >= 0 || (s.hint || "").toLowerCase().indexOf(q) >= 0
        }
        return true
    }
    // Keys of the rows currently shown (also what the tests read; Repeater delegates aren't findable by name).
    readonly property var visibleKeys: {
        var out = []
        for (var i = 0; i < SettingsBridge.specs.length; i++)
            if (visibleRow(SettingsBridge.specs[i])) out.push(SettingsBridge.specs[i].key)
        return out
    }
    function groupCount(g) {
        var n = 0
        for (var i = 0; i < SettingsBridge.specs.length; i++) {
            var s = SettingsBridge.specs[i]
            if (s.group === g && visibleRow(s)) n++
        }
        return n
    }

    SearchField {
        id: sSearch; objectName: "settingsSearch"
        Layout.fillWidth: true
        placeholderText: qsTr("Search settings")
        onTextChanged: page.query = text
    }

    // Specs grouped once (the old nested Repeater built groups x specs rows). Rows are created the first time
    // the page is actually shown, so start-up and tab switches stay light.
    readonly property var byGroup: {
        var m = {}
        for (var i = 0; i < SettingsBridge.specs.length; i++) {
            var sp = SettingsBridge.specs[i]
            if (!m[sp.group]) m[sp.group] = []
            m[sp.group].push(sp)
        }
        return m
    }
    property bool built: false
    onVisibleChanged: if (visible) built = true
    Component.onCompleted: if (visible) built = true

    Repeater {
        model: page.built ? SettingsBridge.groups : []
        delegate: ColumnLayout {
            id: grp
            required property string modelData
            Layout.fillWidth: true; spacing: 4
            visible: page.groupCount(modelData) > 0
            SectionHeader { section: grp.modelData }
            Repeater {
                model: page.byGroup[grp.modelData] || []
                delegate: SettingRow {
                    required property var modelData
                    required property int index
                    objectName: "row_" + modelData.key
                    Layout.fillWidth: true
                    visible: page.visibleRow(modelData)
                    Layout.preferredHeight: visible ? implicitHeight : 0
                    spec: modelData; value: page.vals[modelData.key]
                    enabled: SettingsBridge.available
                    onEdited: (v) => SettingsBridge.setValue(modelData.key, v)
                }
            }
        }
    }

    SectionHeader { section: qsTr("Lists and rules"); visible: page.query === "" }
    ColumnLayout { Layout.fillWidth: true; spacing: 4; visible: page.query === ""
        Repeater {
            model: [
                { n: "bandwidth", t: qsTr("Bandwidth schedule"), s: qsTr("Speed limits by time of day and per website"), i: "timer" },
                { n: "post_rules", t: qsTr("After-download rules"), s: qsTr("Convert, remux or move finished files"), i: "scissors" },
                { n: "subtitle_languages", t: qsTr("Subtitle languages"), s: page.vals.sub_lang || qsTr("None chosen"), i: "list" },
                { n: "site_profiles", t: qsTr("Site profiles"), s: qsTr("Use a download profile automatically for a website"), i: "video" },
                { n: "download_profiles", t: qsTr("Download profiles"), s: qsTr("Rename or remove saved profiles"), i: "folder" },
                { n: "cookie_profiles", t: qsTr("Cookie profiles"), s: qsTr("Saved cookies for sites and accounts"), i: "shield" },
                { n: "url_rules", t: qsTr("URL allowlist and blocklist"), s: qsTr("Choose which websites may be downloaded from"), i: "info" },
                { n: "ignored_links", t: qsTr("Ignored links"), s: qsTr("Links the clipboard and folder watchers skip"), i: "remove" } ]
            delegate: ListRow {
                required property var modelData
                objectName: "open_" + modelData.n
                Layout.fillWidth: true; position: "single"; iconName: modelData.i
                title: modelData.t; subtitle: modelData.s
                onClicked: EditorBridge.open(modelData.n)
            }
        }
    }

    SectionHeader { section: qsTr("Visual effects") }
    Text { Layout.fillWidth: true; wrapMode: Text.Wrap; leftPadding: 8; color: Theme.textMuted
           font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
           text: qsTr("Full adds real glass blur and glow. Balanced keeps the translucent look without the blur. Reduced uses plain surfaces.") }
    SegmentedChoice {
        objectName: "profileChoice"
        label: qsTr("Visual effects"); current: ThemeBridge.profile
        model: [ { label: qsTr("Full"), value: "full" }, { label: qsTr("Balanced"), value: "balanced" }, { label: qsTr("Reduced"), value: "reduced" } ]
        onActivated: (value) => ThemeBridge.setProfile(value)
    }

    SectionHeader { section: qsTr("Animations") }
    Text { Layout.fillWidth: true; wrapMode: Text.Wrap; leftPadding: 8; color: Theme.textMuted
           font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
           text: AccessibilityBridge.osReducedMotion ? qsTr("Your system asks for reduced motion.") : qsTr("Your system allows animations.") }
    SegmentedChoice {
        objectName: "motionChoice"
        label: qsTr("Animations"); current: AccessibilityBridge.motionMode
        model: [ { label: qsTr("Follow system"), value: "auto" }, { label: qsTr("Always reduce"), value: "on" }, { label: qsTr("Always animate"), value: "off" } ]
        onActivated: (value) => AccessibilityBridge.setMotionMode(value)
    }

    SectionHeader { section: qsTr("Progress style") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow {
            objectName: "wavyRow"
            Layout.fillWidth: true; position: "single"; chevron: false
            title: qsTr("Wavy progress bar"); subtitle: qsTr("Animate the filled part of the bar as a wave"); iconName: "wave"
            onClicked: ThemeBridge.setWavyProgress(!ThemeBridge.wavyProgress)
            Switch { checked: ThemeBridge.wavyProgress; onToggled: ThemeBridge.setWavyProgress(checked)
                     Accessible.name: qsTr("Wavy progress bar") }
        }
        WavyProgress { Layout.fillWidth: true; value: 0.55; accessibleName: qsTr("Preview of the progress bar") }
    }

    SectionHeader { section: qsTr("Restore") }
    ListRow { objectName: "resetAll"; Layout.fillWidth: true; position: "single"; iconName: "refresh"; chevron: false
              title: qsTr("Restore default settings"); subtitle: qsTr("Puts every setting above back to its original value")
              onClicked: DialogBridge.show(qsTr("Restore default settings"), qsTr("Put every setting back to its default? Your lists, profiles and downloads are kept."),
                                           [qsTr("Cancel"), qsTr("Restore")], "settings.reset", true) }
    Connections { target: DialogBridge
        function onResult(tag, button, value) { if (tag === "settings.reset" && button === qsTr("Restore")) SettingsBridge.resetAll() } }

    SectionHeader { section: qsTr("About") }
    ListRow { Layout.fillWidth: true; position: "single"; title: qsTr("Interface diagnostics"); subtitle: qsTr("Rendering profile and motion state"); iconName: "info"
              onClicked: page.showDiagnostics() }
}

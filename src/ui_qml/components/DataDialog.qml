import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Read-only tables in tabs (Link info), or a pick-one table with filters (Format explorer).
// info mode: open(jobId) -> AnalyzeBridge.linkInfo.  explore mode: openExplorer(jobId) -> picks call AnalyzeBridge.setSelector.
Popup {
    id: root
    objectName: "dataDialog"
    property string jobId: ""
    property string mode: "info"                 // info | explore
    property var info: ({})
    property var allRows: []
    property int tab: 0
    property string typeFilter: "Any"
    property string textFilter: ""
    property int picked: -1

    readonly property var tabs: [
        { name: qsTr("Formats"), key: "formats", note: qsTr("Every format yt-dlp reported for this link. Hover a row for the raw codec string."),
          cols: [["id", qsTr("ID"), 70], ["type", qsTr("Type"), 100], ["resolution", qsTr("Resolution"), 90], ["fps", qsTr("FPS"), 50],
                 ["video", qsTr("Video codec"), 90], ["audio", qsTr("Audio codec"), 90], ["bitrate", qsTr("Bitrate"), 80],
                 ["size", qsTr("Size"), 80], ["container", qsTr("Container"), 90]] },
        { name: qsTr("Audio"), key: "audio", note: qsTr("The standalone audio streams the site offers."),
          empty: qsTr("This extractor didn't report any standalone audio streams."),
          cols: [["id", qsTr("Format ID"), 90], ["codec", qsTr("Codec"), 100], ["bitrate", qsTr("Bitrate"), 100],
                 ["rate", qsTr("Sample rate"), 120], ["channels", qsTr("Channels"), 90], ["size", qsTr("Size"), 90]] },
        { name: qsTr("Subtitles"), key: "subtitles", note: qsTr("Subtitle languages offered, including auto-generated captions."),
          empty: qsTr("No subtitle tracks reported for this link."), cols: [["v", qsTr("Language"), 300]] },
        { name: qsTr("Chapters"), key: "chapters", note: qsTr("Chapter markers reported by the extractor."),
          empty: qsTr("This link has no chapter markers."),
          cols: [["n", "#", 40], ["title", qsTr("Title"), 360], ["start", qsTr("Start"), 80], ["duration", qsTr("Duration"), 80]] } ]
    readonly property var exploreCols: [["id", qsTr("ID"), 70], ["type", qsTr("Type"), 100], ["resolution", qsTr("Resolution"), 90],
        ["fps", qsTr("FPS"), 50], ["video", qsTr("Video"), 80], ["audio", qsTr("Audio"), 80], ["bitrate", qsTr("Bitrate"), 80],
        ["size", qsTr("Size"), 80], ["channels", qsTr("Channels"), 70], ["rate", qsTr("Sample rate"), 90], ["hdr", qsTr("HDR"), 50],
        ["container", qsTr("Container"), 90]]
    readonly property var curTab: tabs[tab]
    readonly property var shownRows: {
        if (mode === "explore") {
            var q = textFilter.toLowerCase()
            return allRows.filter(function (r) {
                if (typeFilter !== "Any" && r.type !== typeFilter) return false
                return q === "" || JSON.stringify(r).toLowerCase().indexOf(q) >= 0
            })
        }
        var d = info[curTab.key] || []
        return curTab.key === "subtitles" ? d.map(function (s) { return { v: s } }) : d
    }
    readonly property var shownCols: mode === "explore" ? exploreCols : curTab.cols
    function open_info(id) { jobId = id; mode = "info"; info = AnalyzeBridge.linkInfo(id); tab = 0; open() }
    function open_explore(id) { jobId = id; mode = "explore"; allRows = AnalyzeBridge.formatRows(id); picked = -1
                                typeFilter = "Any"; textFilter = ""; open() }
    function useSelected() {
        if (picked < 0 || picked >= shownRows.length) return
        AnalyzeBridge.setSelector(jobId, shownRows[picked].selector); close()
    }

    modal: true; focus: true
    closePolicy: Popup.CloseOnEscape
    anchors.centerIn: Overlay.overlay
    width: Math.min(940, (parent ? parent.width : 940) - 48)
    height: Math.min(640, (parent ? parent.height : 640) - 48)
    padding: 0
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.5) }
    background: Rectangle { radius: Theme.radiusXl; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }

    contentItem: ColumnLayout {
        anchors.margins: Theme.sp(20); spacing: Theme.sp(10)
        Text { Layout.fillWidth: true; Layout.margins: Theme.sp(20); Layout.bottomMargin: 0; wrapMode: Text.Wrap
               text: root.mode === "info" ? (root.info.title || "") : qsTr("Explore formats")
               font.family: Theme.displayFamily; font.pixelSize: Theme.fs(20); font.weight: Font.Bold; color: Theme.text }
        Text { Layout.fillWidth: true; Layout.leftMargin: Theme.sp(20); Layout.rightMargin: Theme.sp(20); wrapMode: Text.Wrap
               visible: root.mode === "info"; text: (root.info.meta || "") + "\n" + (root.info.url || "")
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
        Text { Layout.fillWidth: true; Layout.leftMargin: Theme.sp(20); Layout.rightMargin: Theme.sp(20); wrapMode: Text.Wrap
               visible: root.mode === "explore"
               text: qsTr("Every format this video reports. Picking a video-only row pairs it with the best audio automatically.")
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
        RowLayout {
            Layout.leftMargin: Theme.sp(20); Layout.rightMargin: Theme.sp(20); spacing: 8; visible: root.mode === "info"
            Repeater {
                model: root.tabs
                delegate: GlassButton {
                    required property var modelData
                    required property int index
                    visible: modelData.key !== "chapters" || (root.info.chapters || []).length > 0
                    text: modelData.name + ((root.info[modelData.key] || []).length ? " (" + root.info[modelData.key].length + ")" : "")
                    variant: root.tab === index ? "filled" : "tonal"
                    onClicked: root.tab = index
                }
            }
        }
        RowLayout {
            Layout.leftMargin: Theme.sp(20); Layout.rightMargin: Theme.sp(20); spacing: 8; visible: root.mode === "explore"
            SearchField { objectName: "formatFilter"; Layout.fillWidth: true; placeholderText: qsTr("Filter (resolution, codec, id…)")
                          onTextChanged: root.textFilter = text }
            ChoiceBox { width: 170; value: root.typeFilter; onPicked: (v) => root.typeFilter = v
                        choices: ["Any", "Video+Audio", "Video only", "Audio only"].map(function (x) { return { label: x, value: x } }) }
        }
        Text { Layout.leftMargin: Theme.sp(20); Layout.rightMargin: Theme.sp(20); Layout.fillWidth: true; wrapMode: Text.Wrap
               visible: root.mode === "info" && root.shownRows.length === 0 && !!root.curTab.empty
               text: root.curTab.empty || ""; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted }
        Row {            // header
            Layout.leftMargin: Theme.sp(20); spacing: 8; visible: root.shownRows.length > 0
            Repeater { model: root.shownCols
                       delegate: Text { required property var modelData; width: modelData[2]; text: modelData[1]; elide: Text.ElideRight
                                        font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); font.weight: Font.Bold; color: Theme.primary } }
        }
        ListView {
            id: list
            objectName: "dataRows"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.leftMargin: Theme.sp(20); Layout.rightMargin: Theme.sp(20)
            clip: true; model: root.shownRows; boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { }
            delegate: Rectangle {
                required property var modelData
                required property int index
                width: ListView.view.width; height: Theme.sp(34); radius: 8
                color: root.mode === "explore" && root.picked === index ? Theme.primaryContainer
                       : (index % 2 ? "transparent" : Qt.rgba(1, 1, 1, 0.04))
                Row { anchors.verticalCenter: parent.verticalCenter; x: 4; spacing: 8
                    Repeater { model: root.shownCols
                               delegate: Text { required property var modelData
                                                width: modelData[2]; elide: Text.ElideRight
                                                text: String(parent.parent.parent.modelData[modelData[0]] ?? "—")
                                                font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.text } } }
                MouseArea { anchors.fill: parent; enabled: root.mode === "explore"
                            onClicked: root.picked = index
                            onDoubleClicked: { root.picked = index; root.useSelected() } }
            }
        }
        Text { Layout.leftMargin: Theme.sp(20); visible: root.mode === "explore"
               text: qsTr("%1 of %2 formats").arg(root.shownRows.length).arg(root.allRows.length)
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted }
        RowLayout {
            Layout.margins: Theme.sp(20); Layout.topMargin: 0; spacing: 8
            Item { Layout.fillWidth: true }
            GlassButton { visible: root.mode === "explore"; text: qsTr("Clear chosen format"); variant: "text"
                          onClicked: { AnalyzeBridge.setSelector(root.jobId, ""); root.close() } }
            GlassButton { text: root.mode === "explore" ? qsTr("Cancel") : qsTr("Close"); variant: "tonal"; onClicked: root.close() }
            GlassButton { objectName: "useFormat"; visible: root.mode === "explore"; enabled: root.picked >= 0
                          text: qsTr("Use selected format"); onClicked: root.useSelected() }
        }
    }
}

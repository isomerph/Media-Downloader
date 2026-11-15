import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import MDU.Bridge
import "../components"
import "../theme"

// Library: search, filter chips, grid of tiles (thumbnail, title, details, favourite). Data from HistoryBridge.
PageBase {
    id: page
    title: qsTr("History")
    function focusSearch() { hSearch.forceActiveFocus(); hSearch.selectAll() }
    function clearSearch() { if (hSearch.text.length) { hSearch.clear(); return true } return false }

    SearchField {
        id: hSearch; objectName: "historySearch"
        Layout.fillWidth: true; placeholderText: qsTr("Search your library")
        onTextChanged: HistoryBridge.setQuery(text)
    }
    SegmentedChoice {
        objectName: "historyFilter"
        label: qsTr("Library filter"); current: HistoryBridge.filterKey
        model: [ { label: qsTr("All"), value: "all" }, { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" },
                 { label: qsTr("Favourites"), value: "favorites" }, { label: qsTr("Watch later"), value: "watch_later" }, { label: qsTr("Failed"), value: "failed" } ]
        onActivated: (value) => HistoryBridge.setFilter(value)
    }
    Text {
        Layout.fillWidth: true; leftPadding: 8; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
        visible: HistoryBridge.totalCount > 0
        text: qsTr("%1 shown  ·  %2 total  ·  %3 favourites").arg(HistoryBridge.shownCount).arg(HistoryBridge.totalCount).arg(HistoryBridge.favoriteCount)
    }
    // ---- depth: filters, bulk menu, undo ----
    Flow {
        id: filterRow; objectName: "historyFilters"
        Layout.fillWidth: true; spacing: 8
        ChoiceBox { objectName: "fStatus"; implicitWidth: 150; value: HistoryBridge.filters.status || ""
            choices: [ { label: qsTr("Any status"), value: "" }, { label: qsTr("Completed"), value: "Completed" }, { label: qsTr("Failed"), value: "Failed" } ]
            onPicked: (v) => HistoryBridge.setFilterValue("status", v) }
        ChoiceBox { objectName: "fSite"; implicitWidth: 170; value: HistoryBridge.filters.site || ""
            choices: HistoryBridge.siteChoices; onPicked: (v) => HistoryBridge.setFilterValue("site", v) }
        ChoiceBox { objectName: "fKind"; implicitWidth: 140; value: HistoryBridge.filters.kind || ""
            choices: [ { label: qsTr("Any type"), value: "" }, { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" } ]
            onPicked: (v) => HistoryBridge.setFilterValue("kind", v) }
        ChoiceBox { objectName: "fDays"; implicitWidth: 160; value: HistoryBridge.filters.days || ""
            choices: [ { label: qsTr("Any date"), value: "" }, { label: qsTr("Today"), value: "1" }, { label: qsTr("Last 7 days"), value: "7" },
                       { label: qsTr("Last 30 days"), value: "30" }, { label: qsTr("Last year"), value: "365" } ]
            onPicked: (v) => HistoryBridge.setFilterValue("days", v) }
        ChoiceBox { objectName: "fLength"; implicitWidth: 160; value: HistoryBridge.filters.length || ""
            choices: [ { label: qsTr("Any length"), value: "" }, { label: qsTr("Under 10 min"), value: "short" },
                       { label: qsTr("10 to 60 min"), value: "medium" }, { label: qsTr("Over 1 hour"), value: "long" } ]
            onPicked: (v) => HistoryBridge.setFilterValue("length", v) }
        ChoiceBox { objectName: "fTag"; implicitWidth: 150; value: HistoryBridge.filters.tag || ""
            choices: HistoryBridge.tagChoices; onPicked: (v) => HistoryBridge.setFilterValue("tag", v) }
        GlassButton { objectName: "clearFilters"; variant: "tonal"; text: qsTr("Clear filters"); visible: HistoryBridge.filtersActive
                      onClicked: { hSearch.clear(); HistoryBridge.clearFilters() } }
        GlassButton { objectName: "historyMenuButton"; variant: "tonal"; text: qsTr("More…"); onClicked: moreMenu.popup() }
    }
    Rectangle {
        objectName: "historyUndoBar"; Layout.fillWidth: true; implicitHeight: 48; radius: 24
        visible: HistoryBridge.canUndo; color: Theme.surfaceHigh
        RowLayout { anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 8
            Text { Layout.fillWidth: true; text: HistoryBridge.undoText; color: Theme.text; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); elide: Text.ElideRight }
            GlassButton { objectName: "historyUndo"; variant: "tonal"; text: qsTr("Undo"); onClicked: HistoryBridge.undo() }
            GlassButton { variant: "tonal"; text: qsTr("Dismiss"); onClicked: HistoryBridge.dismissUndo() } }
    }
    property var menuId: ""
    function commands() { return ["export", "import", "verify", "reverifyShown", "report", "clear"] }
    function runCommand(c) {
        if (c === "exportCsv") saveFile.start("csv")
        else if (c === "exportJson") saveFile.start("json")
        else if (c === "exportHtml") saveFile.start("html")
        else if (c === "import") openFile.open()
        else if (c === "verify") HistoryBridge.verifyFiles()
        else if (c === "reverifyShown") HistoryBridge.reverify(page.shownIds())
        else if (c === "report") saveReport.open()
        else if (c === "clear") HistoryBridge.clearHistory()
    }
    function shownIds() {
        var ids = []
        for (var i = 0; i < HistoryBridge.model.rowCount(); i++)
            ids.push(HistoryBridge.model.data(HistoryBridge.model.index(i, 0), Qt.UserRole + 1))
        return ids
    }
    FileDialog { id: saveFile; property string fmt: "csv"; fileMode: FileDialog.SaveFile; title: qsTr("Export history")
                 function start(f) { fmt = f; defaultSuffix = f; nameFilters = ["*." + f]; open() }
                 onAccepted: HistoryBridge.exportTo(selectedFile.toString(), fmt, HistoryBridge.filtersActive) }
    FileDialog { id: openFile; title: qsTr("Import history"); nameFilters: [qsTr("History files (*.json *.csv)"), qsTr("All files (*)")]
                 onAccepted: HistoryBridge.importFrom(selectedFile.toString()) }
    FileDialog { id: saveReport; fileMode: FileDialog.SaveFile; title: qsTr("Verification report"); defaultSuffix: "csv"
                 nameFilters: [qsTr("CSV (*.csv)"), qsTr("JSON (*.json)"), qsTr("Text (*.txt)")]
                 onAccepted: HistoryBridge.exportVerificationReport(selectedFile.toString(), []) }
    Menu {
        id: moreMenu; objectName: "historyMoreMenu"
        font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)
        MenuItem { text: qsTr("Export as CSV…"); onTriggered: page.runCommand("exportCsv") }
        MenuItem { text: qsTr("Export as JSON…"); onTriggered: page.runCommand("exportJson") }
        MenuItem { text: qsTr("Export as HTML…"); onTriggered: page.runCommand("exportHtml") }
        MenuItem { text: qsTr("Import history…"); onTriggered: page.runCommand("import") }
        MenuSeparator { }
        MenuItem { text: qsTr("Verify files on disk"); onTriggered: page.runCommand("verify") }
        MenuItem { text: qsTr("Re-verify shown"); onTriggered: page.runCommand("reverifyShown") }
        MenuItem { text: qsTr("Export verification report…"); onTriggered: page.runCommand("report") }
        MenuSeparator { }
        MenuItem { text: qsTr("Refresh"); onTriggered: HistoryBridge.refresh() }
        MenuItem { text: qsTr("Clear history…"); onTriggered: page.runCommand("clear") }
    }
    Menu {
        id: entryMenu; objectName: "historyEntryMenu"
        font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)
        MenuItem { text: qsTr("Play / open"); onTriggered: HistoryBridge.play(page.menuId) }
        MenuItem { text: qsTr("Open folder"); onTriggered: HistoryBridge.showInFolder(page.menuId) }
        MenuItem { text: qsTr("Copy file path"); onTriggered: HistoryBridge.copyPath(page.menuId) }
        MenuItem { text: qsTr("Copy link"); onTriggered: HistoryBridge.copyUrl(page.menuId) }
        MenuSeparator { }
        MenuItem { text: qsTr("Edit tags…"); onTriggered: HistoryBridge.editTags(page.menuId) }
        MenuItem { text: qsTr("Download again (current settings)"); onTriggered: HistoryBridge.entryAction(page.menuId, "redownload_current") }
        MenuItem { text: qsTr("Download again (previous settings)"); onTriggered: HistoryBridge.entryAction(page.menuId, "redownload_previous") }
        MenuItem { text: qsTr("Use previous settings"); onTriggered: HistoryBridge.entryAction(page.menuId, "use_settings") }
        MenuItem { text: qsTr("Clone download"); onTriggered: HistoryBridge.entryAction(page.menuId, "clone") }
        MenuSeparator { }
        MenuItem { text: qsTr("Re-verify"); onTriggered: HistoryBridge.reverify([page.menuId]) }
        MenuItem { text: qsTr("Verification history"); onTriggered: HistoryBridge.showVerificationHistory(page.menuId) }
        MenuSeparator { }
        MenuItem { text: qsTr("Remove from history"); onTriggered: HistoryBridge.remove(page.menuId) }
    }
    property int limit: 60
    GridLayout {
        id: grid
        Layout.fillWidth: true
        columns: Math.max(2, Math.floor(parent.width / 216)); columnSpacing: 12; rowSpacing: 12
        Repeater {
            id: tiles
            model: HistoryBridge.model
            // Tiles are built only for the first `limit` rows (big libraries stay quick); "Show more" raises it.
            delegate: Loader {
                id: slot
                required property var model
                required property int index
                Layout.fillWidth: true; Layout.preferredWidth: 200
                Layout.preferredHeight: item ? item.implicitHeight : 0
                visible: index < page.limit
                active: index < page.limit
                sourceComponent: HistoryTile {
                    title: slot.model.title; subtitle: slot.model.subtitle; kind: slot.model.kind; thumb: slot.model.thumb
                    favorite: slot.model.favorite; watchLater: slot.model.watchLater; failed: slot.model.failed; fileMissing: slot.model.fileMissing
                    onClicked: HistoryBridge.play(slot.model.entryId)
                    onFavoriteToggled: HistoryBridge.toggleFavorite(slot.model.entryId)
                    onWatchLaterToggled: HistoryBridge.toggleWatchLater(slot.model.entryId)
                    onFolderRequested: HistoryBridge.showInFolder(slot.model.entryId)
                    onCopyRequested: HistoryBridge.copyPath(slot.model.entryId)
                    onRemoveRequested: HistoryBridge.remove(slot.model.entryId)
                    onContextRequested: { page.menuId = slot.model.entryId; entryMenu.popup() }
                }
            }
        }
    }
    GlassButton {
        objectName: "historyMore"; Layout.alignment: Qt.AlignHCenter; variant: "tonal"
        visible: tiles.count > page.limit
        text: qsTr("Show more (%1 left)").arg(tiles.count - page.limit)
        onClicked: page.limit += 60
    }
    EmptyState {
        Layout.fillWidth: true; Layout.topMargin: 24
        visible: tiles.count === 0
        kind: "empty"; iconName: "history"
        title: HistoryBridge.totalCount === 0 ? qsTr("Your library appears here") : qsTr("Nothing matches")
        message: HistoryBridge.totalCount === 0 ? qsTr("Finished downloads show up with thumbnails, favourites and quick actions.")
                                                : qsTr("Try a different search or filter.")
    }
}

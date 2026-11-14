import QtQuick
import QtQuick.Layouts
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

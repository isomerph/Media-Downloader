import QtQuick
import QtQuick.Layouts
import MDU.Bridge
import "../components"
import "../theme"

// Library: search, filter chips, grid of tiles (thumbnail, title, details, favourite). Data from HistoryBridge.
PageBase {
    id: page
    title: qsTr("History")

    SearchField {
        objectName: "historySearch"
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
    GridLayout {
        id: grid
        Layout.fillWidth: true
        columns: Math.max(2, Math.floor(parent.width / 216)); columnSpacing: 12; rowSpacing: 12
        Repeater {
            id: tiles
            model: HistoryBridge.model
            delegate: HistoryTile {
                required property var model
                Layout.fillWidth: true; Layout.preferredWidth: 200
                title: model.title; subtitle: model.subtitle; kind: model.kind; thumb: model.thumb
                favorite: model.favorite; watchLater: model.watchLater; failed: model.failed; fileMissing: model.fileMissing
                onClicked: HistoryBridge.play(model.entryId)
                onFavoriteToggled: HistoryBridge.toggleFavorite(model.entryId)
                onWatchLaterToggled: HistoryBridge.toggleWatchLater(model.entryId)
                onFolderRequested: HistoryBridge.showInFolder(model.entryId)
                onCopyRequested: HistoryBridge.copyPath(model.entryId)
                onRemoveRequested: HistoryBridge.remove(model.entryId)
            }
        }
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

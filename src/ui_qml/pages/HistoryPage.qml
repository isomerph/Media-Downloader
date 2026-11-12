import QtQuick
import QtQuick.Layouts
import "../components"
import "../theme"

PageBase {
    title: qsTr("History")

    SearchField { Layout.fillWidth: true; placeholderText: qsTr("Search your library") }
    SegmentedChoice {
        label: qsTr("Library filter"); current: "all"
        model: [ { label: qsTr("All"), value: "all" }, { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" }, { label: qsTr("Favourites"), value: "fav" } ]
        onActivated: (value) => current = value
    }
    SectionHeader { section: qsTr("Collections") }
    GridLayout {
        Layout.fillWidth: true
        columns: Math.max(2, Math.floor((parent ? parent.width : 900) / 180)); columnSpacing: 12; rowSpacing: 12
        TileCard { title: qsTr("Favourites"); caption: qsTr("Starred items"); iconName: "heart"; from: Theme.primaryContainer; to: Theme.secondaryContainer }
        TileCard { title: qsTr("Watch later"); caption: qsTr("Saved for later"); iconName: "timer"; from: Theme.tertiaryContainer; to: Theme.secondaryContainer }
        TileCard { title: qsTr("Recent"); caption: qsTr("Last 7 days"); iconName: "history"; from: Theme.secondaryContainer; to: Theme.primaryContainer }
    }
    EmptyState { Layout.fillWidth: true; Layout.topMargin: 24; kind: "empty"; iconName: "history"
                 title: qsTr("Your library appears here"); message: qsTr("Finished downloads show up with thumbnails, tags and quick actions.") }
}

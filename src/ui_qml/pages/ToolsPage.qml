import QtQuick
import QtQuick.Layouts
import "../components"
import "../theme"

PageBase {
    title: qsTr("Tools")

    SectionHeader { section: qsTr("Library") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow { Layout.fillWidth: true; position: "first"; title: qsTr("Storage dashboard"); subtitle: qsTr("Sizes per site and folder"); iconName: "folder" }
        ListRow { Layout.fillWidth: true; position: "middle"; title: qsTr("Check folder integrity"); subtitle: qsTr("Find corrupt or truncated files"); iconName: "shield" }
        ListRow { Layout.fillWidth: true; position: "last"; title: qsTr("Export history"); subtitle: qsTr("CSV, JSON or HTML report"); iconName: "download" }
    }
    SectionHeader { section: qsTr("Automation") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow { Layout.fillWidth: true; position: "first"; title: qsTr("Subscriptions"); subtitle: qsTr("Watch channels and playlists"); iconName: "cloud"; badgeColor: Theme.primaryContainer; badgeIcon: Theme.fgPrimaryContainer }
        ListRow { Layout.fillWidth: true; position: "last"; title: qsTr("After-download rules"); subtitle: qsTr("Move, rename or run a command"); iconName: "bolt"; badgeColor: Theme.primaryContainer; badgeIcon: Theme.fgPrimaryContainer }
    }
    SectionHeader { section: qsTr("Media") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow { Layout.fillWidth: true; position: "first"; title: qsTr("Clip a section"); subtitle: qsTr("Download only part of a video"); iconName: "scissors"; badgeColor: Theme.secondaryContainer; badgeIcon: Theme.fgSecondaryContainer }
        ListRow { Layout.fillWidth: true; position: "last"; title: qsTr("Convert audio"); subtitle: qsTr("MP3, M4A, FLAC and more"); iconName: "music"; badgeColor: Theme.secondaryContainer; badgeIcon: Theme.fgSecondaryContainer }
    }
}

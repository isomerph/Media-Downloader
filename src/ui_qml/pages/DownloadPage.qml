import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../components"
import "../theme"

PageBase {
    id: page
    title: qsTr("Download")
    signal toast(string text)
    function focusLink() { urlField.forceActiveFocus() }

    // hero card
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: hero.implicitHeight + 48
        radius: 36
        gradient: Gradient { GradientStop { position: 0; color: Theme.primaryContainer } GradientStop { position: 1; color: Theme.secondaryContainer } }
        ColumnLayout {
            id: hero
            anchors.fill: parent; anchors.margins: 24; spacing: 14
            Text { text: qsTr("What do you want to save?"); font.family: Theme.displayFamily; font.pixelSize: 26; font.weight: Font.Black; color: Theme.fgPrimaryContainer }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: qsTr("Paste a link from any supported site.")
                   font.family: Theme.fontFamily; font.pixelSize: 14; color: Theme.fgPrimaryContainer; opacity: 0.8 }
            TextField {
                id: urlField
                objectName: "urlField"
                Layout.fillWidth: true; implicitHeight: 56
                placeholderText: qsTr("https://...")
                font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody
                color: Theme.text; placeholderTextColor: Theme.textMuted
                leftPadding: 22; rightPadding: 22
                Accessible.name: qsTr("Media link")
                background: Rectangle { radius: height / 2; color: Theme.surfaceHighest
                    border.width: urlField.activeFocus ? 2 : 0; border.color: Theme.primary }
            }
            RowLayout { spacing: 12
                GlassButton { text: qsTr("Analyze"); iconName: "search"; enabled: urlField.text.length > 0
                              onClicked: page.toast(qsTr("Analyze will connect to the engine in the next phase")) }
                GlassButton { text: qsTr("Add to queue"); variant: "tonal"; iconName: "add"; enabled: urlField.text.length > 0 }
                Item { Layout.fillWidth: true }
                GlassButton { text: qsTr("Save to..."); variant: "text"; iconName: "folder" }
            }
        }
    }

    SectionHeader { section: qsTr("Save as") }
    SegmentedChoice {
        label: qsTr("Download type")
        current: "video"
        model: [ { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" }, { label: qsTr("Video only"), value: "video_only" } ]
        onActivated: (value) => current = value
    }

    SectionHeader { section: qsTr("Quick access") }
    GridLayout {
        Layout.fillWidth: true
        columns: Math.max(2, Math.floor((parent ? parent.width : 900) / 180)); columnSpacing: 12; rowSpacing: 12
        TileCard { title: qsTr("Best video"); caption: qsTr("Up to 4K MP4"); iconName: "video"; from: Theme.primaryContainer; to: Theme.secondaryContainer }
        TileCard { title: qsTr("Music"); caption: qsTr("MP3 320 kbps"); iconName: "music"; from: Theme.tertiaryContainer; to: Theme.secondaryContainer }
        TileCard { title: qsTr("Quick 720p"); caption: qsTr("Small and fast"); iconName: "bolt"; from: Theme.secondaryContainer; to: Theme.tertiaryContainer }
        TileCard { title: qsTr("Playlist"); caption: qsTr("Whole list"); iconName: "list"; from: Theme.secondaryContainer; to: Theme.primaryContainer }
    }
    Text {
        Layout.fillWidth: true; wrapMode: Text.Wrap; topPadding: 8
        text: qsTr("Preview: these controls show the new look. They connect to the download engine in the next phase.")
        font.family: Theme.fontFamily; font.pixelSize: 12; color: Theme.textMuted
    }
}

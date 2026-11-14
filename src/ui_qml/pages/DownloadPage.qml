import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../components"
import "../theme"

PageBase {
    id: page
    title: qsTr("Download")
    signal toast(string text)
    Connections { target: AnalyzeBridge; function onAdded() { urlField.clear() } }
    property string preset: "video"
    function focusLink() { urlField.forceActiveFocus() }
    function submit(presetName) {
        if (QueueBridge.addUrl(urlField.text, presetName || page.preset)) urlField.clear()
    }

    // hero card
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: hero.implicitHeight + 48
        radius: 36
        gradient: Gradient { GradientStop { position: 0; color: Theme.primaryContainer } GradientStop { position: 1; color: Theme.secondaryContainer } }
        ColumnLayout {
            id: hero
            anchors.fill: parent; anchors.margins: 24; spacing: 14
            Text { text: qsTr("What do you want to save?"); font.family: Theme.displayFamily; font.pixelSize: Theme.fs(26); font.weight: Font.Black; color: Theme.fgPrimaryContainer }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: qsTr("Paste a link from any supported site.")
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); color: Theme.fgPrimaryContainer; opacity: 0.8 }
            TextField {
                id: urlField
                objectName: "urlField"
                Layout.fillWidth: true; implicitHeight: 56
                onAccepted: page.submit()
                placeholderText: qsTr("https://...")
                font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody
                color: Theme.text; placeholderTextColor: Theme.textMuted
                leftPadding: 22; rightPadding: 22
                Accessible.name: qsTr("Media link")
                background: Rectangle { radius: height / 2; color: Theme.surfaceHighest
                    border.width: urlField.activeFocus ? 2 : 0; border.color: Theme.primary }
            }
            RowLayout { spacing: 12
                GlassButton { objectName: "analyzeNow"; text: qsTr("Analyze"); iconName: "search"; enabled: urlField.text.length > 0 && !AnalyzeBridge.busy
                              onClicked: AnalyzeBridge.analyze(urlField.text) }
                GlassButton { objectName: "downloadNow"; text: qsTr("Download now"); variant: "tonal"; iconName: "download"; enabled: urlField.text.length > 0
                              onClicked: page.submit() }
                Item { Layout.fillWidth: true }
                GlassButton { text: qsTr("Save to..."); variant: "text"; iconName: "folder" }
            }
        }
    }

    AnalyzeCard { Layout.fillWidth: true }

    SectionHeader { section: qsTr("Save as") }
    SegmentedChoice {
        label: qsTr("Download type")
        current: page.preset
        model: [ { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" }, { label: qsTr("Video only"), value: "video_only" } ]
        onActivated: (value) => page.preset = value
    }

    SectionHeader { section: qsTr("Quick access") }
    GridLayout {
        Layout.fillWidth: true
        columns: Math.max(2, Math.floor((parent ? parent.width : 900) / 180)); columnSpacing: 12; rowSpacing: 12
        TileCard { enabled: urlField.text.length > 0; opacity: enabled ? 1 : 0.6; onClicked: page.submit("best_video"); title: qsTr("Best video"); caption: qsTr("Up to 4K MP4"); iconName: "video"; from: Theme.primaryContainer; to: Theme.secondaryContainer }
        TileCard { enabled: urlField.text.length > 0; opacity: enabled ? 1 : 0.6; onClicked: page.submit("music"); title: qsTr("Music"); caption: qsTr("MP3 320 kbps"); iconName: "music"; from: Theme.tertiaryContainer; to: Theme.secondaryContainer }
        TileCard { enabled: urlField.text.length > 0; opacity: enabled ? 1 : 0.6; onClicked: page.submit("quick720"); title: qsTr("Quick 720p"); caption: qsTr("Small and fast"); iconName: "bolt"; from: Theme.secondaryContainer; to: Theme.tertiaryContainer }
        TileCard { title: qsTr("Playlist"); caption: qsTr("Whole list"); iconName: "list"; from: Theme.secondaryContainer; to: Theme.primaryContainer }
    }
    Text {
        Layout.fillWidth: true; wrapMode: Text.Wrap; topPadding: 8
        text: qsTr("Paste a link, then press Download or pick a quick-access tile. Advanced options are still in the classic window for now.")
        font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.textMuted
    }
}

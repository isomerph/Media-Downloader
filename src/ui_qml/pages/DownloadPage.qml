import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import MDU.Bridge
import "../components"
import "../theme"

PageBase {
    id: page
    title: qsTr("Download")
    signal toast(string text)
    readonly property alias linkField: urlField
    function focusLink() { urlField.forceActiveFocus() }
    // Paste, Enter, drop or a pasted multi-line list all end up here: every link analyses itself.
    function submit() {
        if (urlField.text.trim().length === 0) return
        if (AnalyzeBridge.addLinks(urlField.text) > 0) urlField.clear()
    }

    FileDialog { id: linksFile; nameFilters: [qsTr("Text files (*.txt *.csv *.list)"), qsTr("All files (*)")]
                 onAccepted: { var s = AnalyzeBridge.readLinksFile(selectedFile.toString()); if (s) urlField.text = (urlField.text ? urlField.text + "\n" : "") + s } }
    FolderDialog { id: folderDialog; onAccepted: AnalyzeBridge.setSaveFolderUrl(selectedFolder.toString()) }

    // ---- hero: one box for links (or a search) -----------------------------------------------------
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: hero.implicitHeight + Theme.sp(44)
        radius: Theme.sp(32)
        gradient: Gradient { GradientStop { position: 0; color: Theme.primaryContainer } GradientStop { position: 1; color: Theme.secondaryContainer } }
        ColumnLayout {
            id: hero
            anchors.fill: parent; anchors.margins: Theme.sp(22); spacing: Theme.sp(12)
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: qsTr("Enter a link or search for something to download")
                   font.family: Theme.displayFamily; font.pixelSize: Theme.fs(24); font.weight: Font.Black; color: Theme.fgPrimaryContainer }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap
                   text: qsTr("Paste one or many links (one per line). Each is analysed automatically. Drop links here too.")
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.fgPrimaryContainer; opacity: 0.8 }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: Math.max(Theme.sp(56), Math.min(Theme.sp(140), urlField.contentHeight + 30))
                radius: Theme.sp(26); color: Theme.surfaceHighest
                border.width: urlField.activeFocus || drop.containsDrag ? 2 : 0; border.color: Theme.primary
                Flickable {
                    anchors.fill: parent; anchors.leftMargin: 22; anchors.rightMargin: 12; anchors.topMargin: 4; anchors.bottomMargin: 4
                    contentWidth: width; contentHeight: urlField.contentHeight + 20; clip: true
                    TextArea.flickable: TextArea {
                        id: urlField
                        objectName: "urlField"
                        property int lastLength: 0
                        wrapMode: TextEdit.WrapAnywhere
                        placeholderText: qsTr("https://…  or words to search for")
                        font.family: Theme.fontFamily; font.pixelSize: Theme.fs(15)
                        color: Theme.text; placeholderTextColor: Theme.textMuted
                        topPadding: 14; bottomPadding: 14; leftPadding: 0
                        background: null
                        Accessible.name: qsTr("Links to download")
                        Keys.onReturnPressed: (e) => { if (e.modifiers & Qt.ShiftModifier) e.accepted = false; else page.submit() }
                        Keys.onEnterPressed: (e) => { if (e.modifiers & Qt.ShiftModifier) e.accepted = false; else page.submit() }
                        onTextChanged: {          // a paste (a big jump in text) analyses straight away
                            if (text.length - lastLength >= 8 && /https?:\/\//i.test(text)) Qt.callLater(page.submit)
                            lastLength = text.length
                        }
                    }
                }
                DropArea {
                    id: drop; anchors.fill: parent
                    onDropped: (d) => {
                        var t = d.hasUrls ? d.urls.map(function (u) { return u.toString() }).join("\n") : (d.hasText ? d.text : "")
                        if (t) AnalyzeBridge.addLinks(t)
                    }
                }
            }
            Flow {
                Layout.fillWidth: true; spacing: 8
                GlassButton { objectName: "pasteLinks"; text: qsTr("Paste"); iconName: "copy"; variant: "tonal"; onClicked: urlField.paste() }
                GlassButton { objectName: "analyzeLinks"; text: qsTr("Analyze"); iconName: "search"; onClicked: page.submit() }
                GlassButton { objectName: "cleanLinks"; text: qsTr("Clean list"); variant: "tonal"; enabled: urlField.text.length > 0
                              onClicked: urlField.text = AnalyzeBridge.cleanLinks(urlField.text) }
                GlassButton { objectName: "openLinksFile"; text: qsTr("Open links file…"); variant: "tonal"; onClicked: linksFile.open() }
                GlassButton { text: qsTr("Clear"); variant: "text"; enabled: urlField.text.length > 0; onClicked: urlField.clear() }
            }
        }
    }

    // ---- options that apply to the links below (not saved to global settings) ---------------------
    GlassCard {
        Layout.fillWidth: true
        implicitHeight: opts.implicitHeight + Theme.sp(32)
        ColumnLayout {
            id: opts
            anchors.fill: parent; anchors.margins: Theme.sp(16); spacing: Theme.sp(10)
            Text { text: qsTr("Options for these downloads"); font.family: Theme.displayFamily; font.pixelSize: Theme.fs(15)
                   font.weight: Font.Bold; color: Theme.text }
            Flow {
                Layout.fillWidth: true; spacing: 10
                ChoiceBox { objectName: "defaultMedia"; width: 150
                    choices: [ { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" } ]
                    value: AnalyzeBridge.defaultMedia; onPicked: (v) => AnalyzeBridge.setDefaultMedia(v)
                    Accessible.name: qsTr("Save as") }
                ChoiceBox { objectName: "defaultQuality"; width: 150; visible: AnalyzeBridge.defaultMedia === "video"
                    choices: ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"].map(function (q) { return { label: q, value: q } })
                    value: AnalyzeBridge.defaultQuality; onPicked: (v) => AnalyzeBridge.setDefaultQuality(v)
                    Accessible.name: qsTr("Quality") }
                ChoiceBox { objectName: "defaultContainer"; width: 130; visible: AnalyzeBridge.defaultMedia === "video"
                    choices: ["Auto", "MP4", "MKV", "WebM"].map(function (q) { return { label: q, value: q } })
                    value: AnalyzeBridge.defaultContainer; onPicked: (v) => AnalyzeBridge.setDefaultContainer(v)
                    Accessible.name: qsTr("Format") }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Icon { name: "folder"; size: 20; color: Theme.textMuted }
                Text { Layout.fillWidth: true; elide: Text.ElideMiddle; text: AnalyzeBridge.saveFolderLabel
                       font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.text
                       Accessible.name: qsTr("Save to folder") }
                GlassButton { objectName: "browseFolder"; text: qsTr("Save to…"); variant: "tonal"; onClicked: folderDialog.open() }
                GlassButton { visible: AnalyzeBridge.saveFolder !== ""; text: qsTr("Default"); variant: "text"; onClicked: AnalyzeBridge.setSaveFolderUrl("") }
            }
        }
    }

    DownloadOptionsPanel { objectName: "optionsPanel" }

    // ---- links: one card each ----------------------------------------------------------------------
    RowLayout {
        Layout.fillWidth: true; visible: AnalyzeBridge.count > 0
        Text { Layout.fillWidth: true; elide: Text.ElideRight; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
               text: AnalyzeBridge.analyzingCount > 0
                     ? qsTr("%1 links · analysing %2").arg(AnalyzeBridge.count).arg(AnalyzeBridge.analyzingCount)
                     : qsTr("%1 links · %2 ready").arg(AnalyzeBridge.count).arg(AnalyzeBridge.readyCount) }
        GlassButton { objectName: "addAll"; visible: AnalyzeBridge.readyCount > 1; iconName: "add"
                      text: qsTr("Add all (%1)").arg(AnalyzeBridge.readyCount); onClicked: AnalyzeBridge.addAll() }
        GlassButton { text: qsTr("Clear"); variant: "text"; onClicked: AnalyzeBridge.clearAll() }
    }
    Repeater {
        objectName: "linkList"
        model: AnalyzeBridge.jobs
        delegate: LinkCard {
            required property var model
            job: model
            Layout.fillWidth: true
        }
    }
    EmptyState {
        Layout.fillWidth: true; visible: AnalyzeBridge.count === 0
        kind: "empty"; iconName: "download"; title: qsTr("Nothing to analyse yet")
        message: qsTr("Paste links above. Playlists show up with a picker so you can choose what to add.")
    }
}

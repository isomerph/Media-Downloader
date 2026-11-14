import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Result of "Analyze": preview, quality / container / type choices, playlist picker, duplicate warning.
Rectangle {
    id: root
    objectName: "analyzeCard"
    visible: AnalyzeBridge.busy || AnalyzeBridge.ready || AnalyzeBridge.error !== ""
    implicitHeight: body.implicitHeight + 40
    radius: 32
    color: Theme.surfaceContainer
    Accessible.role: Accessible.Pane
    Accessible.name: qsTr("Analysis result")

    ColumnLayout {
        id: body
        anchors.fill: parent; anchors.margins: 20; spacing: 14

        EmptyState {
            Layout.fillWidth: true; visible: AnalyzeBridge.busy
            kind: "loading"; title: qsTr("Analyzing link..."); message: qsTr("Fetching title, formats and playlist items.")
        }
        EmptyState {
            Layout.fillWidth: true; visible: !AnalyzeBridge.busy && AnalyzeBridge.error !== ""
            kind: "error"; iconName: "info"; title: qsTr("Couldn't analyze this link"); message: AnalyzeBridge.error
            actionText: qsTr("Dismiss"); onAction: AnalyzeBridge.reset()
        }

        ColumnLayout {
            Layout.fillWidth: true; spacing: 14; visible: AnalyzeBridge.ready
            RowLayout {
                Layout.fillWidth: true; spacing: 16
                Rectangle {
                    Layout.preferredWidth: 160; Layout.preferredHeight: 90; radius: 18; color: Theme.tertiaryContainer; clip: true
                    Image { anchors.fill: parent; source: AnalyzeBridge.thumbnail; fillMode: Image.PreserveAspectCrop; asynchronous: true
                            visible: AnalyzeBridge.thumbnail !== "" }
                    Icon { anchors.centerIn: parent; name: "video"; size: 32; color: Theme.fgTertiaryContainer; visible: AnalyzeBridge.thumbnail === "" }
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 4
                    Text { Layout.fillWidth: true; text: AnalyzeBridge.title; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                           font.family: Theme.displayFamily; font.pixelSize: Theme.fs(20); font.weight: Font.Bold; color: Theme.text }
                    Text { Layout.fillWidth: true; elide: Text.ElideRight; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                           text: [AnalyzeBridge.uploader, AnalyzeBridge.site, AnalyzeBridge.isPlaylist
                                  ? qsTr("%1 items").arg(AnalyzeBridge.playlistCount) : AnalyzeBridge.duration].filter(function (x) { return x !== "" }).join("  ·  ") }
                }
            }

            SegmentedChoice {
                objectName: "analyzeMedia"
                label: qsTr("Save as"); current: AnalyzeBridge.media
                model: AnalyzeBridge.hasVideo ? [ { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" } ]
                                              : [ { label: qsTr("Audio"), value: "audio" } ]
                onActivated: (value) => AnalyzeBridge.setMedia(value)
            }
            SegmentedChoice {
                objectName: "analyzeQuality"
                visible: AnalyzeBridge.media === "video"
                label: qsTr("Quality"); current: AnalyzeBridge.quality
                model: AnalyzeBridge.qualities.map(function (q) { return { label: q.sizeText !== "" ? q.label + "  ·  ~" + q.sizeText : q.label, value: q.value } })
                onActivated: (value) => AnalyzeBridge.setQuality(value)
            }
            SegmentedChoice {
                objectName: "analyzeContainer"
                visible: AnalyzeBridge.media === "video"
                label: qsTr("Format"); current: AnalyzeBridge.container
                model: AnalyzeBridge.containers.filter(function (c) { return c.available }).map(function (c) { return { label: c.value, value: c.value } })
                onActivated: (value) => AnalyzeBridge.setContainer(value)
            }

            // playlist picker
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6; visible: AnalyzeBridge.isPlaylist
                RowLayout {
                    Layout.fillWidth: true
                    Text { Layout.fillWidth: true; leftPadding: 8; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                           text: qsTr("%1 of %2 selected").arg(AnalyzeBridge.selectedCount).arg(AnalyzeBridge.playlistCount) }
                    GlassButton { text: qsTr("All"); variant: "text"; onClicked: AnalyzeBridge.selectAll(true) }
                    GlassButton { text: qsTr("None"); variant: "text"; onClicked: AnalyzeBridge.selectAll(false) }
                }
                Repeater {
                    model: AnalyzeBridge.entries
                    delegate: CheckDelegate {
                        required property var model
                        Layout.fillWidth: true; implicitHeight: 44
                        checked: model.checked; enabled: !model.failed
                        text: (model.index + 1) + ".  " + model.title + (model.downloaded ? "   " + qsTr("(already downloaded)") : "")
                              + (model.duration !== "" ? "   " + model.duration : "")
                        font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                        contentItem: Text { text: parent.text; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
                                            leftPadding: 4; rightPadding: 40; font: parent.font; color: parent.enabled ? Theme.text : Theme.textMuted }
                        indicator: Rectangle {
                            x: parent.width - width - 8; anchors.verticalCenter: parent.verticalCenter
                            width: 24; height: 24; radius: 8
                            color: parent.checked ? Theme.primary : "transparent"
                            border.width: 2; border.color: parent.checked ? Theme.primary : Theme.outline
                            Icon { anchors.centerIn: parent; name: "check"; size: 16; color: Theme.fgPrimary; visible: parent.parent.checked }
                        }
                        background: Rectangle { color: "transparent" }
                        onToggled: AnalyzeBridge.toggleEntry(model.index)
                        Accessible.name: model.title
                    }
                }
            }

            // duplicate banner
            Rectangle {
                Layout.fillWidth: true; visible: AnalyzeBridge.duplicate; radius: 22
                implicitHeight: dup.implicitHeight + 28
                color: Qt.rgba(Theme.warning.r, Theme.warning.g, Theme.warning.b, 0.16)
                ColumnLayout {
                    id: dup; anchors.fill: parent; anchors.margins: 14; spacing: 6
                    Text { text: qsTr("Possible duplicate"); font.family: Theme.displayFamily; font.pixelSize: Theme.fs(15); font.weight: Font.Bold; color: Theme.warning }
                    Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: AnalyzeBridge.duplicateText
                           font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.text }
                }
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 10
                GlassButton { objectName: "analyzeAdd"; visible: !AnalyzeBridge.duplicate; iconName: "add"
                              text: AnalyzeBridge.isPlaylist ? qsTr("Add %1 to queue").arg(AnalyzeBridge.selectedCount) : qsTr("Add to queue")
                              onClicked: AnalyzeBridge.confirm("download") }
                GlassButton { objectName: "analyzeSkip"; visible: AnalyzeBridge.duplicate; text: qsTr("Skip"); variant: "tonal"; onClicked: AnalyzeBridge.confirm("skip") }
                GlassButton { objectName: "analyzeAnyway"; visible: AnalyzeBridge.duplicate; text: qsTr("Download anyway"); iconName: "download"; onClicked: AnalyzeBridge.confirm("anyway") }
                GlassButton { visible: AnalyzeBridge.duplicate && AnalyzeBridge.canOverwrite; text: qsTr("Overwrite"); variant: "outline"; onClicked: AnalyzeBridge.confirm("overwrite") }
                Item { Layout.fillWidth: true }
                GlassButton { text: qsTr("Cancel"); variant: "text"; onClicked: AnalyzeBridge.reset() }
            }
        }
    }
}

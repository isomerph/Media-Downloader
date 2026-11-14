import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// One pasted link: analysing -> ready (preview, per-link options, playlist picker, duplicate banner) or error.
// Delegate of the Download page's link list; `job` carries the AnalyzeBridge.jobs row roles.
Rectangle {
    id: root
    objectName: "linkCard"
    property var job: ({})
    readonly property string jid: job.jobId || ""
    readonly property bool ready: job.state === "ready"
    implicitHeight: body.implicitHeight + 36
    radius: Theme.sp(28)
    color: Theme.surfaceContainer
    Accessible.role: Accessible.Pane
    Accessible.name: job.title || job.label || qsTr("Link")

    ColumnLayout {
        id: body
        anchors.fill: parent; anchors.margins: Theme.sp(18); spacing: Theme.sp(12)

        // ---- header: thumbnail + text + dismiss --------------------------------------------------
        RowLayout {
            Layout.fillWidth: true; spacing: Theme.sp(14)
            Rectangle {
                Layout.preferredWidth: Theme.sp(128); Layout.preferredHeight: Theme.sp(72)
                Layout.alignment: Qt.AlignTop
                radius: 16; color: Theme.tertiaryContainer; clip: true
                Image { anchors.fill: parent; source: job.thumbnail || ""; fillMode: Image.PreserveAspectCrop; asynchronous: true
                        sourceSize.width: 256; visible: (job.thumbnail || "") !== "" && status === Image.Ready }
                Icon { anchors.centerIn: parent; size: 28; color: Theme.fgTertiaryContainer
                       visible: (job.thumbnail || "") === ""
                       name: job.state === "error" ? "info" : job.isPlaylist ? "list" : "video" }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 3
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                    text: root.ready ? job.title : (job.label || "")
                    font.family: Theme.displayFamily; font.pixelSize: Theme.fs(root.ready ? 18 : 14); font.weight: Font.Bold
                    color: Theme.text
                }
                Text {
                    Layout.fillWidth: true; elide: Text.ElideRight; color: Theme.textMuted
                    font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12)
                    visible: text !== ""
                    text: !root.ready ? "" : [job.uploader, job.site, job.isPlaylist
                           ? qsTr("Playlist · %1 items").arg(job.playlistCount) : job.duration]
                           .filter(function (x) { return x !== "" && x !== undefined }).join("  ·  ")
                }
                Text {          // analysing / error status line
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    visible: job.state !== "ready"
                    text: job.state === "analyzing" ? qsTr("Analyzing…") : (job.error || "")
                    font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                    color: job.state === "error" ? Theme.danger : Theme.textMuted
                }
            }
            IconButton {
                Layout.alignment: Qt.AlignTop
                iconName: "close"; tooltip: qsTr("Remove this link")
                onClicked: AnalyzeBridge.dismiss(root.jid)
            }
        }

        // analysing: indeterminate bar
        Rectangle {
            Layout.fillWidth: true; height: 4; radius: 2; color: Theme.surfaceHighest; clip: true
            visible: job.state === "analyzing"
            Rectangle {
                id: slider; width: parent.width * 0.3; height: parent.height; radius: 2; color: Theme.primary
                SequentialAnimation on x { running: job.state === "analyzing" && !Theme.reducedMotion && root.visible; loops: Animation.Infinite
                    NumberAnimation { from: 0; to: slider.parent.width * 0.7; duration: 900; easing.type: Easing.InOutSine }
                    NumberAnimation { from: slider.parent.width * 0.7; to: 0; duration: 900; easing.type: Easing.InOutSine } }
            }
        }
        RowLayout {
            visible: job.state === "error"; spacing: 8
            GlassButton { text: qsTr("Try again"); iconName: "refresh"; variant: "tonal"; onClicked: AnalyzeBridge.retry(root.jid) }
        }

        // ---- per-link options (wrap instead of overflowing) -------------------------------------
        Flow {
            Layout.fillWidth: true; spacing: 10; visible: root.ready
            ChoiceBox {
                objectName: "linkMedia"; width: 150
                choices: job.hasVideo ? [ { label: qsTr("Video"), value: "video" }, { label: qsTr("Audio"), value: "audio" } ]
                                      : [ { label: qsTr("Audio"), value: "audio" } ]
                value: job.media; onPicked: (v) => AnalyzeBridge.setMedia(root.jid, v)
                Accessible.name: qsTr("Save as")
            }
            ChoiceBox {
                objectName: "linkQuality"; width: 190; visible: job.media === "video"
                choices: (job.qualities || []).map(function (q) { return { label: q.sizeText !== "" ? q.label + "  ·  ~" + q.sizeText : q.label, value: q.value } })
                value: job.quality; onPicked: (v) => AnalyzeBridge.setQuality(root.jid, v)
                Accessible.name: qsTr("Quality")
            }
            ChoiceBox {
                objectName: "linkContainer"; width: 130; visible: job.media === "video"
                choices: (job.containers || []).filter(function (c) { return c.available }).map(function (c) { return { label: c.value, value: c.value } })
                value: job.container; onPicked: (v) => AnalyzeBridge.setContainer(root.jid, v)
                Accessible.name: qsTr("Format")
            }
        }

        // ---- playlist picker (virtualised: big playlists stay fast) -----------------------------
        ColumnLayout {
            Layout.fillWidth: true; spacing: 6; visible: root.ready && job.isPlaylist
            Flow {
                Layout.fillWidth: true; spacing: 6
                Text { height: 36; verticalAlignment: Text.AlignVCenter; rightPadding: 8; color: Theme.textMuted
                       font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                       text: qsTr("%1 of %2 selected").arg(job.selectedCount || 0).arg(job.playlistCount || 0) }
                GlassButton { text: qsTr("All"); variant: "text"; onClicked: AnalyzeBridge.selectAll(root.jid, true) }
                GlassButton { text: qsTr("None"); variant: "text"; onClicked: AnalyzeBridge.selectAll(root.jid, false) }
                GlassButton { text: qsTr("Invert"); variant: "text"; onClicked: AnalyzeBridge.selectRange(root.jid, "invert", 0, 0) }
                GlassButton { text: qsTr("New only"); variant: "text"; onClicked: AnalyzeBridge.selectRange(root.jid, "new", 0, 0) }
            }
            ListView {
                id: entries
                objectName: "playlistEntries"
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(contentHeight, Theme.sp(280))
                clip: true; boundsBehavior: Flickable.StopAtBounds
                model: job.entries || []
                ScrollBar.vertical: ScrollBar { }
                delegate: CheckDelegate {
                    required property var modelData
                    required property int index
                    width: ListView.view.width; implicitHeight: 40
                    checked: modelData.checked; enabled: !modelData.failed
                    text: (modelData.index + 1) + ".  " + modelData.title + (modelData.downloaded ? "   " + qsTr("(already downloaded)") : "")
                          + (modelData.duration !== "" ? "   " + modelData.duration : "")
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
                    onToggled: AnalyzeBridge.toggleEntry(root.jid, modelData.index)
                    Accessible.name: modelData.title
                }
            }
        }

        // ---- duplicate banner -------------------------------------------------------------------
        Rectangle {
            Layout.fillWidth: true; visible: root.ready && job.duplicate; radius: 20
            implicitHeight: dup.implicitHeight + 24
            color: Qt.rgba(Theme.warning.r, Theme.warning.g, Theme.warning.b, 0.16)
            ColumnLayout {
                id: dup; anchors.fill: parent; anchors.margins: 12; spacing: 4
                Text { text: qsTr("Possible duplicate"); font.family: Theme.displayFamily; font.pixelSize: Theme.fs(14); font.weight: Font.Bold; color: Theme.warning }
                Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: job.duplicateText || ""
                       font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.text }
            }
        }

        Text { Layout.fillWidth: true; visible: root.ready && (job.selector || "") !== ""; wrapMode: Text.Wrap
               text: qsTr("Using exact format: %1").arg(job.selector || "")
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); color: Theme.primary }

        // ---- actions ----------------------------------------------------------------------------
        Flow {
            Layout.fillWidth: true; spacing: 8; visible: root.ready
            GlassButton { objectName: "linkAdd"; visible: !job.duplicate; iconName: "add"
                          text: job.isPlaylist ? qsTr("Add %1 to queue").arg(job.selectedCount || 0) : qsTr("Add to queue")
                          onClicked: AnalyzeBridge.confirm(root.jid, "download") }
            GlassButton { objectName: "linkSkip"; visible: job.duplicate; text: qsTr("Skip"); variant: "tonal"; onClicked: AnalyzeBridge.confirm(root.jid, "skip") }
            GlassButton { objectName: "linkAnyway"; visible: job.duplicate; text: qsTr("Add anyway"); iconName: "add"; onClicked: AnalyzeBridge.confirm(root.jid, "anyway") }
            GlassButton { objectName: "linkInfo"; text: qsTr("More info"); iconName: "info"; variant: "text"; onClicked: dataDialog.open_info(root.jid) }
            GlassButton { objectName: "linkFormats"; visible: job.media === "video"; text: qsTr("Explore formats"); iconName: "list"
                          variant: "text"; onClicked: dataDialog.open_explore(root.jid) }
            GlassButton { visible: job.duplicate && job.canOverwrite; text: qsTr("Overwrite"); variant: "outline"; onClicked: AnalyzeBridge.confirm(root.jid, "overwrite") }
        }
    }
    DataDialog { id: dataDialog }
}

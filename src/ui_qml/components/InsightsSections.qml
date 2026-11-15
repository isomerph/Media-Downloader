import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import MDU.Bridge
import "../theme"

// Statistics, supported sites, storage cleanup and the duplicate finder (Tools page sections).
ColumnLayout {
    id: root
    spacing: 12
    function refresh() { InsightsBridge.refreshStats(); InsightsBridge.refreshCleanup() }
    Component.onCompleted: { refresh(); InsightsBridge.loadSites() }
    FolderDialog { id: dupDialog; onAccepted: InsightsBridge.findDuplicates(selectedFolder.toString()) }
    component Muted: Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13) }
    component Card: Rectangle { Layout.fillWidth: true; radius: 28; color: Theme.surfaceContainer; default property alias body: col.data
                                implicitHeight: col.implicitHeight + 32
                                ColumnLayout { id: col; anchors.fill: parent; anchors.margins: 16; spacing: 8 } }

    // ---- statistics ----
    SectionHeader { section: qsTr("Statistics") }
    SegmentedChoice {
        objectName: "statsRange"; label: qsTr("Statistics range"); current: InsightsBridge.range
        model: [ { label: qsTr("7 days"), value: "7" }, { label: qsTr("30 days"), value: "30" }, { label: qsTr("90 days"), value: "90" }, { label: qsTr("All time"), value: "all" } ]
        onActivated: (v) => InsightsBridge.setRange(v)
    }
    GridLayout {
        columns: 4; columnSpacing: 8; rowSpacing: 8; Layout.fillWidth: true
        Repeater {
            model: InsightsBridge.stats.kpis || []
            delegate: Rectangle {
                required property var modelData
                Layout.fillWidth: true; Layout.preferredWidth: 100; implicitHeight: 72; radius: 20; color: Theme.secondaryContainer
                Column { anchors.centerIn: parent; spacing: 2
                    Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.value; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(18); font.weight: Font.Black; color: Theme.fgSecondaryContainer }
                    Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.label; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(11); color: Theme.textMuted } }
            }
        }
    }
    Card {
        Muted { text: qsTr("Downloads per %1").arg(InsightsBridge.stats.granularity || "day") }
        Row {
            Layout.fillWidth: true; Layout.preferredHeight: 90; spacing: 2
            Repeater {
                model: InsightsBridge.stats.series || []
                delegate: Item {
                    required property var modelData
                    width: Math.max(2, (parent.width - 2 * ((InsightsBridge.stats.series || []).length)) / Math.max(1, (InsightsBridge.stats.series || []).length)); height: 90
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: Math.max(modelData.count > 0 ? 3 : 0, parent.height * modelData.ratio)
                                radius: 3; color: modelData.failed > 0 && modelData.success === 0 ? Theme.danger : Theme.primary }
                }
            }
        }
    }
    Card {
        Muted { text: qsTr("Top sites") }
        Repeater { model: InsightsBridge.stats.sites || []
            delegate: Text { required property var modelData; Layout.fillWidth: true; elide: Text.ElideRight; color: Theme.text
                             font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                             text: modelData.name + "  ·  " + qsTr("%1 downloads").arg(modelData.count) + "  ·  " + modelData.data + "  ·  " + modelData.speed } }
        Muted { text: qsTr("Formats") }
        Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.text; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
               text: (InsightsBridge.stats.formats || []).map(function (f) { return f.name + " " + f.count }).join("   ") }
    }

    // ---- cleanup ----
    SectionHeader { section: qsTr("Storage cleanup") }
    Card {
        objectName: "cleanupCard"
        Muted { text: qsTr("Free space at %1: %2").arg(InsightsBridge.cleanup.folder || "").arg(InsightsBridge.cleanup.free || "") }
        Muted { text: qsTr("%1 partial file(s), %2").arg(InsightsBridge.cleanup.partials || 0).arg(InsightsBridge.cleanup.partialSize || "0 B") }
        Muted { text: qsTr("%1 completed download(s), %2. Oldest: %3").arg(InsightsBridge.cleanup.completed || 0).arg(InsightsBridge.cleanup.completedSize || "0 B").arg(InsightsBridge.cleanup.oldest || "-") }
        Flow { Layout.fillWidth: true; spacing: 8
            GlassButton { text: qsTr("Open folder"); variant: "tonal"; onClicked: InsightsBridge.openFolder() }
            GlassButton { objectName: "removePartials"; text: qsTr("Remove orphaned partial files…"); variant: "tonal"; onClicked: InsightsBridge.removePartials() }
            StepperField { id: oldN; label: qsTr("count"); from: 1; to: 20; value: 3; onPicked: (v) => value = v }
            GlassButton { objectName: "deleteOldest"; text: qsTr("Delete oldest"); variant: "tonal"; onClicked: InsightsBridge.deleteOldest(oldN.value) }
        }
    }

    // ---- duplicates ----
    SectionHeader { section: qsTr("Duplicate finder") }
    Card {
        Muted { text: qsTr("Finds files with the same name or identical contents, and suggests which to keep.") }
        Muted { visible: InsightsBridge.duplicates.running; text: qsTr("Scanning…") }
        Muted { visible: InsightsBridge.duplicates.done; objectName: "dupSummary"
                text: (InsightsBridge.duplicates.groups || []).length === 0 ? qsTr("No duplicates found") : qsTr("%1 group(s) found").arg((InsightsBridge.duplicates.groups || []).length) }
        Repeater { model: InsightsBridge.duplicates.groups || []
            delegate: ColumnLayout { required property var modelData; Layout.fillWidth: true; spacing: 2
                Text { text: modelData.kind === "content" ? qsTr("Identical contents") : qsTr("Same name"); color: Theme.primary; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12); font.weight: Font.DemiBold }
                Repeater { model: modelData.files
                    delegate: RowLayout { required property var modelData; required property int index; Layout.fillWidth: true
                        property var group: parent.parent.modelData
                        Text { Layout.fillWidth: true; elide: Text.ElideMiddle; color: Theme.text; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(12)
                               text: modelData + (group.keeper === modelData ? "  " + qsTr("(suggested keeper)") : "") }
                        CircleButton { diameter: 32; iconName: "trash"; tooltip: qsTr("Delete this copy"); onClicked: InsightsBridge.deleteDuplicate(modelData) } } } } }
        RowLayout {
            GlassButton { objectName: "dupStart"; text: qsTr("Choose folder…"); iconName: "folder"; visible: !InsightsBridge.duplicates.running; onClicked: dupDialog.open() }
            GlassButton { text: qsTr("Stop"); variant: "tonal"; visible: InsightsBridge.duplicates.running; onClicked: InsightsBridge.cancelDuplicates() }
        }
    }

    // ---- supported sites ----
    SectionHeader { section: qsTr("Supported sites") }
    Card {
        SearchField { id: siteSearch; objectName: "siteSearch"; Layout.fillWidth: true; placeholderText: qsTr("Filter by name, hostname or description")
                      onTextChanged: InsightsBridge.searchSites(text) }
        Muted { objectName: "siteCount"
                text: InsightsBridge.sitesLoading ? qsTr("Loading extractor list…") : qsTr("%1 of %2 extractors").arg(InsightsBridge.sites.matches || 0).arg(InsightsBridge.sites.total || 0) }
        Repeater { model: (InsightsBridge.sites.rows || []).slice(0, 40)
            delegate: RowLayout { required property var modelData; Layout.fillWidth: true
                Text { Layout.fillWidth: true; elide: Text.ElideRight; color: Theme.text; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13)
                       text: modelData.name + (modelData.description ? " — " + modelData.description : "") }
                CircleButton { diameter: 32; iconName: "copy"; tooltip: qsTr("Copy URL pattern"); onClicked: InsightsBridge.copyText(modelData.pattern) } } }
        Muted { visible: (InsightsBridge.sites.matches || 0) > 40; text: qsTr("Showing the first 40. Type to narrow the list.") }
    }
}

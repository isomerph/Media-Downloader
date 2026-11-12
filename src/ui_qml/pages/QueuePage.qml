import QtQuick
import QtQuick.Layouts
import "../components"
import "../theme"

PageBase {
    title: qsTr("Queue")

    SegmentedChoice {
        label: qsTr("Queue filter"); current: "all"
        model: [ { label: qsTr("All"), value: "all" }, { label: qsTr("Active"), value: "active" }, { label: qsTr("Done"), value: "done" }, { label: qsTr("Failed"), value: "failed" } ]
        onActivated: (value) => current = value
    }
    SectionHeader { section: qsTr("Downloading") }
    DownloadCard { Layout.fillWidth: true; title: qsTr("Sample lecture - Part 1"); subtitle: "youtube.com  ·  1080p MP4"
                   status: "downloading"; progress: 0.62; speedText: "8.4 MB/s"; etaText: qsTr("1 min left") }
    SectionHeader { section: qsTr("Up next") }
    DownloadCard { Layout.fillWidth: true; title: qsTr("Sample podcast episode"); subtitle: "soundcloud.com  ·  MP3 320"; status: "queued" }
    SectionHeader { section: qsTr("Finished") }
    DownloadCard { Layout.fillWidth: true; title: qsTr("Sample music video"); subtitle: "vimeo.com  ·  720p"; status: "done" }
    DownloadCard { Layout.fillWidth: true; title: qsTr("Sample private video"); subtitle: qsTr("Sign-in required"); status: "failed" }
    EmptyState { Layout.fillWidth: true; Layout.topMargin: 16; kind: "error"; iconName: "info"
                 title: qsTr("Preview of an error state"); message: qsTr("Real failures will show here with a clear reason and a Retry action."); actionText: qsTr("Retry") }
}

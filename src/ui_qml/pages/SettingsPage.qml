import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import MDU.Bridge
import "../components"
import "../theme"

// Appearance controls talk to the theme / accessibility bridges; everyday download settings talk to SettingsBridge.
PageBase {
    id: page
    title: qsTr("Settings")
    signal showDiagnostics()
    readonly property var vals: SettingsBridge.values

    function spec(key) { for (var i = 0; i < SettingsBridge.specs.length; i++) if (SettingsBridge.specs[i].key === key) return SettingsBridge.specs[i]; return null }

    FolderDialog { id: folderDialog; onAccepted: SettingsBridge.setFolderUrl(selectedFolder.toString()) }

    SectionHeader { section: qsTr("Downloads") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow {
            objectName: "folderRow"
            Layout.fillWidth: true; position: "first"; iconName: "folder"
            title: qsTr("Save folder"); subtitle: page.vals.folder || ""
            enabled: SettingsBridge.available
            onClicked: folderDialog.open()
        }
        ListRow {
            Layout.fillWidth: true; position: "middle"; chevron: false; iconName: "bolt"
            title: qsTr("Downloads at once"); subtitle: qsTr("How many run in parallel")
            Row {
                spacing: 8
                CircleButton { diameter: 40; iconName: "remove"; tooltip: qsTr("Fewer at once"); enabled: SettingsBridge.available && (page.vals.max_concurrent_downloads || 2) > 1
                               onClicked: SettingsBridge.setValue("max_concurrent_downloads", (page.vals.max_concurrent_downloads || 2) - 1) }
                Text { objectName: "concurrentValue"; width: 28; horizontalAlignment: Text.AlignHCenter; anchors.verticalCenter: parent.verticalCenter
                       text: page.vals.max_concurrent_downloads || 2; font.family: Theme.displayFamily; font.pixelSize: 18; font.weight: Font.Bold; color: Theme.text }
                CircleButton { diameter: 40; iconName: "add"; tooltip: qsTr("More at once"); enabled: SettingsBridge.available && (page.vals.max_concurrent_downloads || 2) < 10
                               onClicked: SettingsBridge.setValue("max_concurrent_downloads", (page.vals.max_concurrent_downloads || 2) + 1) }
            }
        }
        ListRow {
            Layout.fillWidth: true; position: "last"; chevron: false; iconName: "timer"
            title: qsTr("Speed limit"); subtitle: page.vals.speed_limit || ""
            ComboBox {
                id: speedCombo
                objectName: "speedCombo"
                implicitWidth: 150; implicitHeight: 40
                model: (page.spec("speed_limit") || { choices: [] }).choices
                currentIndex: Math.max(0, model.indexOf(page.vals.speed_limit))
                enabled: SettingsBridge.available
                onActivated: SettingsBridge.setValue("speed_limit", currentText)
                Accessible.name: qsTr("Speed limit")
                font.family: Theme.fontFamily; font.pixelSize: 14
                background: Rectangle { radius: 20; color: Theme.secondaryContainer; border.width: speedCombo.visualFocus ? 2 : 0; border.color: Theme.primary }
                contentItem: Text { leftPadding: 16; text: speedCombo.displayText; font: speedCombo.font; color: Theme.fgSecondaryContainer; verticalAlignment: Text.AlignVCenter }
                indicator: Icon { x: speedCombo.width - width - 12; anchors.verticalCenter: parent.verticalCenter; name: "chevron"; size: 18; rotation: 90; color: Theme.fgSecondaryContainer }
                delegate: ItemDelegate {
                    required property var modelData
                    required property int index
                    width: speedCombo.width; height: 40
                    contentItem: Text { text: modelData; font: speedCombo.font; color: Theme.text; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { color: highlighted || hovered ? Theme.surfaceHighest : "transparent" }
                    highlighted: speedCombo.highlightedIndex === index
                }
                popup: Popup {
                    y: speedCombo.height + 4; width: speedCombo.width; padding: 6
                    implicitHeight: Math.min(contentItem.implicitHeight + 12, 300)
                    contentItem: ListView { clip: true; implicitHeight: contentHeight; model: speedCombo.popup.visible ? speedCombo.delegateModel : null; currentIndex: speedCombo.highlightedIndex }
                    background: Rectangle { radius: 18; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }
                }
            }
        }
    }
    SegmentedChoice {
        objectName: "containerChoice"
        label: qsTr("Video format"); current: page.vals.container || "Auto"
        model: ((page.spec("container") || { choices: [] }).choices).map(function (c) { return { label: c, value: c } })
        onActivated: (value) => SettingsBridge.setValue("container", value)
    }

    SectionHeader { section: qsTr("Files") }
    Repeater {
        model: [ { k: "avoid_overwrite", t: qsTr("Never overwrite existing files"), s: qsTr("Adds (1), (2)... to repeated names"), i: "shield" },
                 { k: "embed_metadata", t: qsTr("Embed title and artist"), s: qsTr("Write tags into the file"), i: "info" },
                 { k: "download_thumb", t: qsTr("Save thumbnail"), s: qsTr("Keep the cover image"), i: "video" },
                 { k: "download_subs", t: qsTr("Download subtitles"), s: qsTr("Languages: %1").arg(page.vals.sub_lang || "en"), i: "list" },
                 { k: "sponsorblock", t: qsTr("Remove sponsor segments"), s: qsTr("Skips sponsors, intros and outros"), i: "scissors" } ]
        delegate: ListRow {
            required property var modelData
            required property int index
            Layout.fillWidth: true; chevron: false; iconName: modelData.i
            position: index === 0 ? "first" : index === 4 ? "last" : "middle"
            title: modelData.t; subtitle: modelData.s
            enabled: SettingsBridge.available
            onClicked: SettingsBridge.setValue(modelData.k, !page.vals[modelData.k])
            Switch { checked: !!page.vals[modelData.k]; onToggled: SettingsBridge.setValue(modelData.k, checked)
                     Accessible.name: modelData.t }
        }
    }

    SectionHeader { section: qsTr("Network") }
    TextField {
        objectName: "proxyField"
        Layout.fillWidth: true; implicitHeight: 52
        placeholderText: qsTr("Proxy, e.g. http://127.0.0.1:8080 (optional)")
        text: page.vals.proxy || ""
        enabled: SettingsBridge.available
        font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody; color: Theme.text; placeholderTextColor: Theme.textMuted
        leftPadding: 20; rightPadding: 20
        Accessible.name: qsTr("Proxy")
        background: Rectangle { radius: height / 2; color: Theme.surfaceContainer; border.width: parent.activeFocus ? 2 : 0; border.color: Theme.primary }
        onEditingFinished: SettingsBridge.setValue("proxy", text)
    }

    SectionHeader { section: qsTr("Theme") }
    SegmentedChoice {
        objectName: "themeChoice"
        label: qsTr("Theme"); current: ThemeBridge.themeName
        model: [ { label: qsTr("Dark"), value: "dark" }, { label: qsTr("Light"), value: "light" } ]
        onActivated: (value) => ThemeBridge.setTheme(value)
    }

    SectionHeader { section: qsTr("Visual effects") }
    Text { Layout.fillWidth: true; wrapMode: Text.Wrap; leftPadding: 8; color: Theme.textMuted
           font.family: Theme.fontFamily; font.pixelSize: 13
           text: qsTr("Full adds real glass blur and glow. Balanced keeps the translucent look without the blur. Reduced uses plain surfaces.") }
    SegmentedChoice {
        objectName: "profileChoice"
        label: qsTr("Visual effects"); current: ThemeBridge.profile
        model: [ { label: qsTr("Full"), value: "full" }, { label: qsTr("Balanced"), value: "balanced" }, { label: qsTr("Reduced"), value: "reduced" } ]
        onActivated: (value) => ThemeBridge.setProfile(value)
    }

    SectionHeader { section: qsTr("Animations") }
    Text { Layout.fillWidth: true; wrapMode: Text.Wrap; leftPadding: 8; color: Theme.textMuted
           font.family: Theme.fontFamily; font.pixelSize: 13
           text: AccessibilityBridge.osReducedMotion ? qsTr("Your system asks for reduced motion.") : qsTr("Your system allows animations.") }
    SegmentedChoice {
        objectName: "motionChoice"
        label: qsTr("Animations"); current: AccessibilityBridge.motionMode
        model: [ { label: qsTr("Follow system"), value: "auto" }, { label: qsTr("Always reduce"), value: "on" }, { label: qsTr("Always animate"), value: "off" } ]
        onActivated: (value) => AccessibilityBridge.setMotionMode(value)
    }

    SectionHeader { section: qsTr("Progress style") }
    ColumnLayout { Layout.fillWidth: true; spacing: 3
        ListRow {
            objectName: "wavyRow"
            Layout.fillWidth: true; position: "single"; chevron: false
            title: qsTr("Wavy progress bar"); subtitle: qsTr("Animate the filled part of the bar as a wave"); iconName: "wave"
            onClicked: ThemeBridge.setWavyProgress(!ThemeBridge.wavyProgress)
            Switch { checked: ThemeBridge.wavyProgress; onToggled: ThemeBridge.setWavyProgress(checked)
                     Accessible.name: qsTr("Wavy progress bar") }
        }
        WavyProgress { Layout.fillWidth: true; value: 0.55; accessibleName: qsTr("Preview of the progress bar") }
    }

    SectionHeader { section: qsTr("About") }
    ListRow { Layout.fillWidth: true; position: "single"; title: qsTr("Interface diagnostics"); subtitle: qsTr("Rendering profile and motion state"); iconName: "info"
              onClicked: page.showDiagnostics() }
}

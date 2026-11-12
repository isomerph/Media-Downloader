import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../components"
import "../theme"

// Appearance controls are live: they talk to the Python bridges.
PageBase {
    id: page
    title: qsTr("Settings")
    signal showDiagnostics()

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

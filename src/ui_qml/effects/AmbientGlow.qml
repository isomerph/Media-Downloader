import QtQuick
import "../theme"

// Soft coloured light behind the content. Drifts slowly; static when motion is reduced,
// and hidden entirely in the "reduced" rendering profile.
Item {
    id: root
    visible: Theme.glow || Theme.shadows
    opacity: Theme.dark ? 0.55 : 0.28

    GlowBlob {
        id: a
        tone: Theme.primary
        x: -120; y: -160
        SequentialAnimation on x {
            running: Theme.glow && root.visible; loops: Animation.Infinite
            NumberAnimation { to: -60; duration: 9000; easing.type: Easing.InOutSine }
            NumberAnimation { to: -120; duration: 9000; easing.type: Easing.InOutSine }
        }
    }
    GlowBlob {
        id: b
        tone: Theme.accentDownloading
        diameter: 420
        x: root.width - 320; y: root.height - 300
        SequentialAnimation on y {
            running: Theme.glow && root.visible; loops: Animation.Infinite
            NumberAnimation { to: root.height - 360; duration: 11000; easing.type: Easing.InOutSine }
            NumberAnimation { to: root.height - 300; duration: 11000; easing.type: Easing.InOutSine }
        }
    }
}

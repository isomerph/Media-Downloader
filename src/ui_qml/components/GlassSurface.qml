import QtQuick
import QtQuick.Effects
import "../theme"

// Liquid-glass surface for FLOATING elements only (nav, header buttons, dock, sheet controls).
//   Full     : real backdrop blur of `blurSource`, translucent tint, edge + specular highlights
//   Balanced : translucent tint with edge + specular highlights (no blur cost)
//   Reduced  : opaque tonal surface
Item {
    id: root
    property Item blurSource: null
    property real cornerRadius: 28
    property color tint: Theme.surfaceHigh
    property real tintOpacity: Theme.blur ? 0.50 : (Theme.glow ? 0.80 : 0.94)
    property bool shadow: true
    default property alias content: body.data
    readonly property bool blurActive: Theme.blur && blurSource !== null && width > 0 && height > 0

    function syncRect() {
        if (blurSource) ses.sourceRect = blurSource.mapFromItem(root, 0, 0, root.width, root.height)
    }
    onXChanged: syncRect(); onYChanged: syncRect(); onWidthChanged: syncRect(); onHeightChanged: syncRect()
    onBlurSourceChanged: syncRect()
    Component.onCompleted: syncRect()

    // soft drop shadow
    Rectangle { id: shadowSrc; anchors.fill: parent; radius: root.cornerRadius; color: "black"; visible: false }
    MultiEffect {
        anchors.fill: shadowSrc; source: shadowSrc
        visible: root.shadow && Theme.shadows
        shadowEnabled: true; shadowColor: "#000000"; shadowOpacity: Theme.dark ? 0.45 : 0.22
        shadowBlur: 1.0; shadowVerticalOffset: 8; autoPaddingEnabled: true
    }

    // blur layer
    Rectangle { id: maskRect; anchors.fill: parent; radius: root.cornerRadius; visible: false; layer.enabled: true }
    ShaderEffectSource {
        id: ses
        anchors.fill: parent
        sourceItem: root.blurSource
        visible: false
        live: root.blurActive
    }
    MultiEffect {
        anchors.fill: parent
        source: ses
        visible: root.blurActive
        blurEnabled: true; blur: 1.0; blurMax: 40
        saturation: 0.25
        maskEnabled: true; maskSource: maskRect
    }

    // tint
    Rectangle {
        anchors.fill: parent; radius: root.cornerRadius
        color: Qt.rgba(root.tint.r, root.tint.g, root.tint.b, root.tintOpacity)
        // edge highlight
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, Theme.dark ? 0.16 : 0.55)
        // specular sheen along the top
        Rectangle {
            anchors.fill: parent; anchors.margins: 1
            radius: Math.max(0, root.cornerRadius - 1)
            visible: !Theme.reducedMotion || Theme.blur || Theme.glow
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, Theme.dark ? 0.13 : 0.35) }
                GradientStop { position: 0.45; color: Qt.rgba(1, 1, 1, 0.0) }
            }
        }
    }
    Item { id: body; anchors.fill: parent }
}

import QtQuick
import QtQuick.Effects
import "../theme"

// Translucent rounded surface. With `interactive: true` it morphs: the corners tighten
// on hover and press, which is the Expressive "shape morph" feedback.
Item {
    id: root
    property real cornerRadius: Theme.radiusXl
    property color tint: Theme.surfaceContainer
    property real tintOpacity: Theme.glassOpacity
    property bool elevated: false
    property bool interactive: false
    property alias hovered: hover.hovered
    default property alias content: body.data
    signal clicked()

    implicitWidth: 240
    implicitHeight: 120

    // Shadow lives on a sibling so the card's content isn't rasterised into a layer.
    Rectangle {
        id: shadowSource
        anchors.fill: surfaceRect
        radius: surfaceRect.radius
        color: "black"
        visible: false
    }
    MultiEffect {
        anchors.fill: shadowSource
        source: shadowSource
        visible: root.elevated && Theme.shadows
        shadowEnabled: true
        shadowColor: "#000000"
        shadowOpacity: 0.32
        shadowBlur: 0.9
        shadowVerticalOffset: 6
        autoPaddingEnabled: true
    }

    Rectangle {
        id: surfaceRect
        anchors.fill: parent
        radius: root.interactive && (hover.hovered || press.pressed) ? Math.max(12, root.cornerRadius - 8) : root.cornerRadius
        color: Qt.rgba(root.tint.r, root.tint.g, root.tint.b, root.tintOpacity)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, Theme.dark ? 0.09 : 0.0) // faint light edge in dark mode
        Behavior on radius { NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeSpring } }

        // Inner hairline gives the glass edge in light mode too.
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            color: "transparent"
            border.width: 1
            border.color: Qt.rgba(Theme.outlineVariant.r, Theme.outlineVariant.g, Theme.outlineVariant.b, 0.55)
        }
        // Hover/press state layer.
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            color: Theme.primary
            opacity: !root.interactive ? 0 : press.pressed ? 0.12 : hover.hovered ? 0.06 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.durFast } }
        }
    }

    Item { id: body; anchors.fill: parent }

    HoverHandler { id: hover; enabled: root.interactive; cursorShape: Qt.PointingHandCursor }
    TapHandler { id: press; enabled: root.interactive; onTapped: root.clicked() }
}

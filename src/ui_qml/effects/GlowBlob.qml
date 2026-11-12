import QtQuick
import QtQuick.Shapes

// One soft radial light.
Shape {
    id: blob
    property color tone: "#A78BFA"
    property real diameter: 520
    width: diameter
    height: diameter
    preferredRendererType: Shape.GeometryRenderer
    ShapePath {
        strokeColor: "transparent"
        fillGradient: RadialGradient {
            centerX: blob.diameter / 2
            centerY: blob.diameter / 2
            centerRadius: blob.diameter / 2
            focalX: centerX
            focalY: centerY
            GradientStop { position: 0.0; color: Qt.rgba(blob.tone.r, blob.tone.g, blob.tone.b, 0.55) }
            GradientStop { position: 1.0; color: Qt.rgba(blob.tone.r, blob.tone.g, blob.tone.b, 0.0) }
        }
        startX: 0; startY: 0
        PathLine { x: blob.diameter; y: 0 }
        PathLine { x: blob.diameter; y: blob.diameter }
        PathLine { x: 0; y: blob.diameter }
        PathLine { x: 0; y: 0 }
    }
}

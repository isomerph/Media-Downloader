import QtQuick
import QtQuick.Shapes
import "../theme"

// Download / playback-style progress: a clean thin track, animated fill, subtle highlight and a clear
// round position thumb. With `wavy` (user option, off by default) the filled part becomes a gentle wave.
Item {
    id: root
    property real value: 0
    property bool wavy: Theme.wavy
    property bool interactive: false
    property color fillColor: Theme.primary
    property color trackColor: Theme.outlineVariant
    property real phase: 0
    property string accessibleName: qsTr("Progress")
    signal seek(real position)

    implicitHeight: 28
    implicitWidth: 240
    readonly property real clamped: Math.max(0, Math.min(1, value))
    readonly property real endX: clamped * (width - 16) + 8
    Accessible.role: Accessible.ProgressBar
    Accessible.name: accessibleName
    Accessible.description: Math.round(clamped * 100) + "%"

    NumberAnimation on phase {
        running: root.wavy && !Theme.reducedMotion && root.visible
        from: 0; to: Math.PI * 2; duration: 1800; loops: Animation.Infinite
    }

    // track
    Rectangle {
        x: 8; width: parent.width - 16; height: 4; radius: 2
        anchors.verticalCenter: parent.verticalCenter
        color: root.trackColor
    }
    // straight fill
    Rectangle {
        id: straight
        visible: !root.wavy
        x: 8; width: Math.max(0, root.endX - 8); height: 5; radius: 2.5
        anchors.verticalCenter: parent.verticalCenter
        color: root.fillColor
        Behavior on width { enabled: !Theme.reducedMotion; NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }
        Rectangle { anchors.top: parent.top; anchors.topMargin: 1; x: 2; width: Math.max(0, parent.width - 4); height: 1
                    radius: 0.5; color: Qt.rgba(1, 1, 1, 0.38) }
    }
    // wavy fill
    Shape {
        visible: root.wavy
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: root.fillColor; strokeWidth: 4; fillColor: "transparent"; capStyle: ShapePath.RoundCap
            PathPolyline {
                path: {
                    var pts = [], n = Math.max(2, Math.floor((root.endX - 8) / 3)), amp = 5
                    for (var i = 0; i <= n; i++) {
                        var x = 8 + (root.endX - 8) * i / n
                        var fade = Math.min(1, (x - 8) / 14)          // flat at the start, like the reference
                        pts.push(Qt.point(x, root.height / 2 + Math.sin(x / 9 - root.phase) * amp * fade))
                    }
                    return pts
                }
            }
        }
    }
    // thumb
    Rectangle {
        x: root.endX - width / 2; anchors.verticalCenter: parent.verticalCenter
        width: drag.pressed ? 22 : 18; height: width; radius: width / 2
        color: root.fillColor
        border.width: 3; border.color: Theme.background
        Behavior on width { NumberAnimation { duration: Theme.durFast } }
        Behavior on x { enabled: !Theme.reducedMotion && !drag.pressed; NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }
    }
    MouseArea {
        id: drag
        anchors.fill: parent; enabled: root.interactive
        function pos(mx) { return Math.max(0, Math.min(1, (mx - 8) / (root.width - 16))) }
        onPressed: (m) => root.seek(pos(m.x))
        onPositionChanged: (m) => { if (pressed) root.seek(pos(m.x)) }
    }
}

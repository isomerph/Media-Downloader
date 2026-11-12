import QtQuick
import "../theme"

// Rounded progress bar. value 0..1; `indeterminate` shows a travelling segment (static when motion is reduced).
Item {
    id: root
    property real value: 0
    property bool indeterminate: false
    property color barColor: Theme.accentDownloading
    implicitHeight: 8
    implicitWidth: 200
    Accessible.role: Accessible.ProgressBar
    Accessible.name: qsTr("Progress")
    Accessible.description: indeterminate ? qsTr("Working") : Math.round(value * 100) + "%"

    Rectangle { anchors.fill: parent; radius: height / 2; color: Theme.surfaceHighest }
    Item {
        anchors.fill: parent
        clip: true
        Rectangle {
            id: bar
            height: parent.height
            radius: height / 2
            color: root.barColor
            width: root.indeterminate ? parent.width * 0.3 : Math.max(parent.height, parent.width * Math.min(1, Math.max(0, root.value)))
            x: 0
            Behavior on width { enabled: !root.indeterminate; NumberAnimation { duration: Theme.durMedium; easing.type: Theme.easeStandard } }
            SequentialAnimation on x {
                running: root.indeterminate && !Theme.reducedMotion && root.visible
                loops: Animation.Infinite
                NumberAnimation { from: -bar.width; to: root.width; duration: 1200; easing.type: Easing.InOutQuad }
            }
        }
    }
}

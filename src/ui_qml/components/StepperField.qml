import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

// - value +   for whole numbers. `picked(value)` fires on user change.
Row {
    id: root
    property int value: 0
    property int from: 0
    property int to: 100
    property int step: 1
    property string label: ""
    signal picked(int value)
    spacing: 8
    function clamp(v) { return Math.max(from, Math.min(to, v)) }
    CircleButton { diameter: 40; iconName: "remove"; tooltip: qsTr("Decrease %1").arg(root.label); enabled: root.enabled && root.value > root.from
                   onClicked: root.picked(root.clamp(root.value - root.step)) }
    Text { objectName: "stepperValue"; width: Math.max(32, implicitWidth + 8); horizontalAlignment: Text.AlignHCenter; anchors.verticalCenter: parent.verticalCenter
           text: root.value; font.family: Theme.displayFamily; font.pixelSize: Theme.fs(18); font.weight: Font.Bold; color: Theme.text
           Accessible.role: Accessible.StaticText; Accessible.name: root.label + " " + root.value }
    CircleButton { diameter: 40; iconName: "add"; tooltip: qsTr("Increase %1").arg(root.label); enabled: root.enabled && root.value < root.to
                   onClicked: root.picked(root.clamp(root.value + root.step)) }
}

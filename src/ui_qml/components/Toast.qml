import QtQuick
import "../theme"

// Brief, non-blocking notification. Call show("text"). Announced to assistive tech via its accessible name.
GlassSurface {
    id: root
    objectName: "toast"
    property string message: ""
    cornerRadius: height / 2
    height: 48; width: label.implicitWidth + 40
    opacity: 0; visible: opacity > 0.01
    tint: Theme.surfaceHighest
    Accessible.role: Accessible.AlertMessage
    Accessible.name: message
    function show(text) { message = text; opacity = 1; hideTimer.restart() }
    Behavior on opacity { NumberAnimation { duration: Theme.durMedium } }
    Timer { id: hideTimer; interval: 2600; onTriggered: root.opacity = 0 }
    Text { id: label; anchors.centerIn: parent; text: root.message; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); color: Theme.text }
}

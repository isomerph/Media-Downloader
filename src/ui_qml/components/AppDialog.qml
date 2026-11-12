import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "../theme"

// Modal dialog on a glass panel with a scrim. Put content in the default slot.
Popup {
    id: root
    property string title: ""
    property string acceptText: qsTr("OK")
    property string rejectText: qsTr("Cancel")
    property bool showReject: true
    default property alias content: slot.data
    signal accepted()
    signal rejected()

    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    anchors.centerIn: Overlay.overlay
    width: Math.min(520, (parent ? parent.width : 520) - 48)
    padding: 0

    enter: Transition {
        ParallelAnimation {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.durMedium }
            NumberAnimation { property: "scale"; from: 0.92; to: 1; duration: Theme.durMedium; easing.type: Theme.easeSpring }
        }
    }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.durFast } }

    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.5) }
    background: Rectangle {
        radius: Theme.radiusXl
        color: Theme.surfaceHigh
        border.width: 1
        border.color: Theme.outlineVariant
    }
    contentItem: ColumnLayout {
        spacing: Theme.spaceLg
        Text {
            Layout.fillWidth: true; Layout.margins: Theme.spaceXl; Layout.bottomMargin: 0
            text: root.title; wrapMode: Text.Wrap
            font.family: Theme.fontFamily; font.pixelSize: Theme.sizeHeadline - 2; font.weight: Font.DemiBold
            color: Theme.text
            Accessible.role: Accessible.Heading
        }
        Item {
            id: slot
            Layout.fillWidth: true; Layout.leftMargin: Theme.spaceXl; Layout.rightMargin: Theme.spaceXl
            implicitHeight: childrenRect.height
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            Layout.margins: Theme.spaceXl; Layout.topMargin: 0
            spacing: Theme.spaceSm
            GlassButton { visible: root.showReject; variant: "text"; text: root.rejectText
                          onClicked: { root.rejected(); root.close() } }
            GlassButton { text: root.acceptText; onClicked: { root.accepted(); root.close() } }
        }
    }
}

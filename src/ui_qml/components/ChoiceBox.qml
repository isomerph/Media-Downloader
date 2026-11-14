import QtQuick
import QtQuick.Controls.Basic
import "../theme"

// Pill drop-down over [{value, label}] choices. `value` is the current value; `picked(value)` fires on user choice.
ComboBox {
    id: root
    property var choices: []
    property var value: null
    signal picked(var value)
    implicitWidth: 230; implicitHeight: 40
    model: choices
    textRole: "label"
    currentIndex: {
        for (var i = 0; i < choices.length; i++) if (String(choices[i].value) === String(value)) return i
        return -1
    }
    displayText: currentIndex >= 0 ? choices[currentIndex].label : ""
    onActivated: (i) => picked(choices[i].value)
    font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)
    background: Rectangle { radius: height / 2; color: Theme.secondaryContainer; opacity: root.enabled ? 1 : 0.5
                            border.width: root.visualFocus ? 2 : 0; border.color: Theme.primary }
    contentItem: Text { leftPadding: 16; rightPadding: 34; text: root.displayText; font: root.font; elide: Text.ElideRight
                        color: Theme.fgSecondaryContainer; verticalAlignment: Text.AlignVCenter }
    indicator: Icon { x: root.width - width - 12; anchors.verticalCenter: parent.verticalCenter; name: "chevron"; size: 18; rotation: 90; color: Theme.fgSecondaryContainer }
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: root.width; height: 40
        contentItem: Text { text: modelData.label; font: root.font; color: Theme.text; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight; leftPadding: 6 }
        background: Rectangle { color: highlighted || hovered ? Theme.surfaceHighest : "transparent" }
        highlighted: root.highlightedIndex === index
    }
    popup: Popup {
        y: root.height + 4; width: Math.max(root.width, 200); padding: 6
        implicitHeight: Math.min(contentItem.implicitHeight + 12, 320)
        contentItem: ListView { clip: true; implicitHeight: contentHeight; model: root.popup.visible ? root.delegateModel : null; currentIndex: root.highlightedIndex }
        background: Rectangle { radius: 18; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }
    }
}

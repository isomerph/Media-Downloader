import QtQuick
import QtQuick.Layouts
import "../theme"

// Scrolling page body. Floating nav (left), header (top) and dock (bottom) sit ABOVE this content,
// so the insets keep the first/last items clear of them while content can scroll underneath.
Item {
    id: root
    property string title: ""
    property int topInset: Theme.headerHeight + Theme.floatInset
    property int leftInset: Theme.navWidth + Theme.floatInset * 2
    property int rightInset: Theme.floatInset + 8
    property int bottomInset: Theme.dockHeight + Theme.floatInset * 3
    property alias flick: flick
    default property alias content: column.data

    Flickable {
        id: flick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight + root.topInset + root.bottomInset
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        Accessible.role: Accessible.Pane
        Accessible.name: root.title

        ColumnLayout {
            id: column
            x: root.leftInset
            y: root.topInset
            width: Math.min(900, flick.width - root.leftInset - root.rightInset)
            spacing: Theme.spaceLg
        }
    }
}

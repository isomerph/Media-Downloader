import QtQuick
import "../theme"

Text {
    property string section: ""
    text: section
    font.family: Theme.displayFamily; font.pixelSize: Theme.fs(16); font.weight: Font.Bold
    color: Theme.primary
    leftPadding: 8
    Accessible.role: Accessible.Heading
    Accessible.name: section
}

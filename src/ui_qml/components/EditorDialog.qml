import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import MDU.Bridge
import "../theme"

// Renders any application.editors.Editor: tabs of record lists, text boxes and checklists.
// Open one with EditorBridge.open("<name>"). Saving is validated in Python; the message is shown here.
Popup {
    id: root
    objectName: "editorDialog"
    property var schema: ({ panes: [] })
    property var working: ({})
    property int paneIndex: 0
    property string errorText: ""
    readonly property var pane: schema.panes && schema.panes.length ? schema.panes[Math.min(paneIndex, schema.panes.length - 1)] : null

    modal: true; focus: true
    closePolicy: Popup.CloseOnEscape
    anchors.centerIn: Overlay.overlay
    width: Math.min(820, (parent ? parent.width : 820) - 48)
    height: Math.min(680, (parent ? parent.height : 680) - 48)
    padding: 0
    enter: Transition { ParallelAnimation {
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.durMedium }
        NumberAnimation { property: "scale"; from: 0.94; to: 1; duration: Theme.durMedium; easing.type: Theme.easeSpring } } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.durFast } }
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.5) }
    background: Rectangle { radius: Theme.radiusXl; color: Theme.surfaceHigh; border.width: 1; border.color: Theme.outlineVariant }

    function load(s) {
        var w = {}
        for (var i = 0; i < s.panes.length; i++) {
            var p = s.panes[i]
            if (p.kind === "records") w[p.id] = JSON.parse(JSON.stringify(p.records))
            else if (p.kind === "text") w[p.id] = p.value
            else if (p.kind === "checklist") w[p.id] = { selected: p.selected.slice(), extra: p.extra || "" }
        }
        schema = s; working = w; paneIndex = 0; errorText = ""
    }
    function checkState() { return (pane && working[pane.id]) || { selected: [], extra: "" } }
    function setPane(id, v) { var w = Object.assign({}, working); w[id] = v; working = w }
    function showField(f, rec) {
        if (!f.show_if) return true
        var v = rec[f.show_if.key]
        if (f.show_if.value !== undefined) return v === f.show_if.value
        if (f.show_if.not !== undefined) return v !== f.show_if.not
        return !!v
    }
    function save() {
        var r = EditorBridge.save(schema.name, working)
        if (r.ok) { errorText = ""; close() } else errorText = r.error || qsTr("Could not save.")
    }
    Connections { target: EditorBridge; function onOpened() { root.load(EditorBridge.schema); root.open() } }

    contentItem: ColumnLayout {
        spacing: 12
        Text { Layout.fillWidth: true; Layout.margins: 24; Layout.bottomMargin: 0; text: root.schema.title || ""; wrapMode: Text.Wrap
               font.family: Theme.fontFamily; font.pixelSize: Theme.sizeHeadline - 2; font.weight: Font.DemiBold; color: Theme.text
               Accessible.role: Accessible.Heading }
        Text { Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; visible: text !== ""; text: root.schema.intro || ""; wrapMode: Text.Wrap
               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted }
        // tabs
        Row { Layout.leftMargin: 24; spacing: 8; visible: root.schema.panes.length > 1
            Repeater { model: root.schema.panes
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    objectName: "editorTab" + index
                    height: 36; width: tabText.implicitWidth + 32; radius: 18
                    color: root.paneIndex === index ? Theme.secondaryContainer : "transparent"
                    border.width: root.paneIndex === index ? 0 : 1; border.color: Theme.outlineVariant
                    Accessible.role: Accessible.PageTab; Accessible.name: modelData.title
                    Text { id: tabText; anchors.centerIn: parent; text: modelData.title; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)
                           color: root.paneIndex === index ? Theme.fgSecondaryContainer : Theme.text }
                    MouseArea { anchors.fill: parent; onClicked: root.paneIndex = index }
                } } }

        Loader {
            id: paneLoader
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.leftMargin: 24; Layout.rightMargin: 24
            sourceComponent: !root.pane ? null : root.pane.kind === "records" ? recordsC : root.pane.kind === "text" ? textC : checklistC
        }

        Text { Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; visible: text !== ""; text: root.errorText; wrapMode: Text.Wrap
               objectName: "editorError"; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); color: Theme.danger
               Accessible.role: Accessible.AlertMessage }
        RowLayout { Layout.alignment: Qt.AlignRight; Layout.margins: 24; Layout.topMargin: 0; spacing: 8
            GlassButton { objectName: "editorCancel"; variant: "text"; text: qsTr("Cancel"); onClicked: root.close() }
            GlassButton { objectName: "editorSave"; text: root.schema.saveText || qsTr("Save"); onClicked: root.save() } }
    }

    // ---- text pane
    Component { id: textC
        TextInputField { objectName: "editorText"; multiline: true; monospace: true
                         text: root.working[root.pane.id] || ""; placeholder: root.pane.placeholder || ""; label: root.pane.title
                         onTextChanged: if (input && input.activeFocus) root.setPane(root.pane.id, text)
                         onCommitted: (t) => root.setPane(root.pane.id, t) } }

    // ---- checklist pane
    Component { id: checklistC
        ColumnLayout { id: cl; spacing: 10
            property string filter: ""
            SearchField { Layout.fillWidth: true; placeholderText: qsTr("Filter..."); onTextChanged: cl.filter = text.toLowerCase() }
            ScrollView { Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: availableWidth
                Flow { width: parent.width; spacing: 6
                    Repeater { model: root.pane.items
                        delegate: CheckBox {
                            required property var modelData
                            visible: modelData.label.toLowerCase().indexOf(cl.filter) >= 0
                            width: visible ? implicitWidth + 12 : 0
                            text: modelData.label
                            checked: (root.checkState().selected || []).indexOf(modelData.value) >= 0
                            font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14); palette.windowText: Theme.text
                            onToggled: {
                                var st = Object.assign({selected: [], extra: ""}, root.checkState()); var sel = st.selected.slice()
                                var i = sel.indexOf(modelData.value)
                                if (checked && i < 0) sel.push(modelData.value)
                                if (!checked && i >= 0) sel.splice(i, 1)
                                st.selected = sel; root.setPane(root.pane.id, st)
                            } } } } }
            Text { text: root.pane.extraLabel || ""; font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted }
            TextInputField { objectName: "editorExtra"; Layout.fillWidth: true; text: root.checkState().extra || ""; placeholder: "en-GB, pt-BR"; label: root.pane.extraLabel || ""
                             onCommitted: (t) => { var st = Object.assign({selected: [], extra: ""}, root.checkState()); st.extra = t; root.setPane(root.pane.id, st) } }
        } }

    // ---- records pane
    Component { id: recordsC
        ColumnLayout { spacing: 10
            Text { Layout.fillWidth: true; visible: !!root.pane.intro; text: root.pane.intro || ""; wrapMode: Text.Wrap
                   font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted }
            ScrollView { Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: availableWidth
                ColumnLayout { width: parent.width; spacing: 10
                    Text { visible: (root.working[root.pane.id] || []).length === 0; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; topPadding: 24
                           text: qsTr("Nothing here yet."); font.family: Theme.fontFamily; font.pixelSize: Theme.sizeBody; color: Theme.textMuted }
                    Repeater {
                        model: (root.working[root.pane.id] || []).length
                        delegate: Rectangle {
                            id: card
                            required property int index
                            readonly property var rec: (root.working[root.pane.id] || [])[index] || ({})
                            objectName: "recordCard" + index
                            Layout.fillWidth: true; radius: 24; color: Theme.surfaceContainer
                            implicitHeight: cardCol.implicitHeight + 28
                            ColumnLayout { id: cardCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 } spacing: 8
                                RowLayout { Layout.fillWidth: true; spacing: 4
                                    Text { Layout.fillWidth: true; elide: Text.ElideRight
                                           text: (card.rec[root.pane.titleKey] || qsTr("New entry")) + (card.rec._note ? "  —  " + card.rec._note : "")
                                           font.family: Theme.fontFamily; font.pixelSize: Theme.fs(16); font.weight: Font.DemiBold
                                           color: card.rec._warn ? Theme.danger : Theme.text }
                                    Switch { visible: !!root.pane.toggleKey; checked: !!card.rec[root.pane.toggleKey]; Accessible.name: qsTr("Enabled")
                                             onToggled: root.editRecord(card.index, root.pane.toggleKey, checked) }
                                    CircleButton { visible: !!root.pane.reorder; diameter: 36; iconName: "chevron"; rotation: -90; tooltip: qsTr("Move up"); enabled: card.index > 0
                                                   onClicked: root.moveRecord(card.index, -1) }
                                    CircleButton { visible: !!root.pane.reorder; diameter: 36; iconName: "chevron"; rotation: 90; tooltip: qsTr("Move down")
                                                   enabled: card.index < (root.working[root.pane.id] || []).length - 1; onClicked: root.moveRecord(card.index, 1) }
                                    CircleButton { visible: !!root.pane.duplicate; diameter: 36; iconName: "add"; tooltip: qsTr("Duplicate"); onClicked: root.copyRecord(card.index) }
                                    CircleButton { objectName: "removeRecord" + card.index; diameter: 36; iconName: "close"; tooltip: qsTr("Remove"); onClicked: root.removeRecord(card.index) }
                                }
                                Repeater { model: root.pane.fields
                                    delegate: RowLayout {
                                        required property var modelData
                                        visible: root.showField(modelData, card.rec)
                                        Layout.fillWidth: true; spacing: 12
                                        Text { Layout.preferredWidth: 170; Layout.alignment: Qt.AlignTop; topPadding: 10; text: modelData.label; wrapMode: Text.Wrap
                                               font.family: Theme.fontFamily; font.pixelSize: Theme.fs(13); color: Theme.textMuted }
                                        SettingControl { Layout.fillWidth: true; fill: true; fieldFill: Theme.surfaceHighest; spec: modelData; value: card.rec[modelData.key]
                                                         onEdited: (v) => root.editRecord(card.index, modelData.key, v) }
                                    } }
                            }
                        } } } }
            GlassButton { visible: !root.pane.noAdd && (!root.pane.max || (root.working[root.pane.id] || []).length < root.pane.max)
                          objectName: "addRecord"; variant: "tonal"; text: root.pane.addLabel || qsTr("Add"); onClicked: root.addRecord() }
        } }

    function addRecord() { var l = (working[pane.id] || []).slice(); l.push(JSON.parse(JSON.stringify(pane.new))); setPane(pane.id, l) }
    function removeRecord(i) { var l = working[pane.id].slice(); l.splice(i, 1); setPane(pane.id, l) }
    function copyRecord(i) { var l = working[pane.id].slice(); var c = JSON.parse(JSON.stringify(l[i])); c.id = ""; c.name = (c.name || "") + " (copy)"; l.splice(i + 1, 0, c); setPane(pane.id, l) }
    function moveRecord(i, d) { var l = working[pane.id].slice(); var j = i + d; if (j < 0 || j >= l.length) return; var t = l[i]; l[i] = l[j]; l[j] = t; setPane(pane.id, l) }
    function editRecord(i, key, v) { var l = working[pane.id].slice(); var r = Object.assign({}, l[i]); r[key] = v; l[i] = r; setPane(pane.id, l) }
}

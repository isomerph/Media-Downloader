import QtQuick
import QtQuick.Dialogs
import MDU.Bridge

// File pickers for the menu actions. Python does the work; this only chooses files.
Item {
    id: root
    property var linkField: null              // the Download page's link box
    signal themeToggle()
    signal focusLinks()

    FileDialog { id: openLinks; title: qsTr("Import links"); nameFilters: [qsTr("Text files (*.txt)"), qsTr("All files (*)")]
                 onAccepted: AppBridge.importLinks(selectedFile.toString()) }
    FileDialog { id: saveLinks; title: qsTr("Export links"); fileMode: FileDialog.SaveFile; defaultSuffix: "txt"
                 nameFilters: [qsTr("Text files (*.txt)")]
                 onAccepted: AppBridge.exportLinks(selectedFile.toString(), root.linkField ? root.linkField.text : "") }
    FileDialog { id: saveJob; title: qsTr("Export job file"); fileMode: FileDialog.SaveFile; defaultSuffix: "json"
                 nameFilters: [qsTr("JSON (*.json)")]
                 onAccepted: AppBridge.exportJobFile(selectedFile.toString(), root.linkField ? root.linkField.text : "") }
    FileDialog { id: openJob; title: qsTr("Import job file"); nameFilters: [qsTr("JSON (*.json)"), qsTr("All files (*)")]
                 onAccepted: AppBridge.importJobFile(selectedFile.toString()) }
    FileDialog { id: saveAll; title: qsTr("Export everything"); fileMode: FileDialog.SaveFile; defaultSuffix: "json"
                 nameFilters: [qsTr("JSON (*.json)")]; onAccepted: AppBridge.exportEverything(selectedFile.toString()) }
    FileDialog { id: openAll; title: qsTr("Import everything"); nameFilters: [qsTr("JSON (*.json)"), qsTr("All files (*)")]
                 onAccepted: AppBridge.importEverything(selectedFile.toString()) }
    FileDialog { id: saveReport; property string fmt: "json"; title: qsTr("Save queue report"); fileMode: FileDialog.SaveFile
                 onAccepted: AppBridge.exportQueueReport(selectedFile.toString(), fmt) }
    FileDialog { id: saveDiag; title: qsTr("Save diagnostic bundle"); fileMode: FileDialog.SaveFile; defaultSuffix: "zip"
                 nameFilters: [qsTr("Zip archives (*.zip)")]; onAccepted: AppBridge.writeDiagnostics(selectedFile.toString()) }

    Connections {
        target: AppBridge
        function onCommandRequested(cmd) {
            if (cmd === "import") openLinks.open()
            else if (cmd === "export") saveLinks.open()
            else if (cmd === "jobExport") saveJob.open()
            else if (cmd === "jobImport") openJob.open()
            else if (cmd === "everythingExport") saveAll.open()
            else if (cmd === "everythingImport") openAll.open()
            else if (cmd === "report") DialogBridge.show(qsTr("Queue report"), qsTr("Which format?"), ["Cancel", "JSON", "CSV", "HTML"], "reportFormat")
            else if (cmd === "theme") root.themeToggle()
            else if (cmd === "focusLinks") root.focusLinks()
        }
        function onSaveDiagnosticsRequested(name) { saveDiag.currentFile = "file:///" + name; saveDiag.open() }
        function onLinksReady(text) {
            if (!root.linkField) return
            root.linkField.text = (root.linkField.text ? root.linkField.text + "\n" : "") + text
        }
    }
    Connections {
        target: EngineBridge
        function onLinksReady(text) {
            if (!root.linkField) return
            root.linkField.text = (root.linkField.text ? root.linkField.text + "\n" : "") + text
        }
    }
    Connections {
        target: DialogBridge
        function onResult(tag, button, value) {
            if (tag === "reportFormat" && button !== "Cancel" && button !== "") {
                saveReport.fmt = button.toLowerCase(); saveReport.nameFilters = [button + " (*." + button.toLowerCase() + ")"]
                saveReport.defaultSuffix = button.toLowerCase(); saveReport.open()
            }
        }
    }
}

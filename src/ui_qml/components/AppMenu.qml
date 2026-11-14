import QtQuick
import QtQuick.Controls.Basic
import MDU.Bridge
import "../theme"

// The widget window's File / Tools / Help menus in one place.
Menu {
    id: root
    objectName: "appMenu"
    signal paletteRequested()
    font.family: Theme.fontFamily; font.pixelSize: Theme.fs(14)

    component Item_: MenuItem { property string cmd: ""; property string keys: ""
                                text: keys ? text0 + "    " + keys : text0; property string text0: ""
                                onTriggered: AppBridge.run(cmd) }
    Menu { title: qsTr("File")
        Item_ { text0: qsTr("Import links…"); keys: "Ctrl+O"; cmd: "import" }
        Item_ { text0: qsTr("Export links…"); keys: "Ctrl+S"; cmd: "export" }
        MenuSeparator { }
        Item_ { text0: qsTr("Export job file…"); cmd: "jobExport" }
        Item_ { text0: qsTr("Import job file…"); cmd: "jobImport" }
        MenuSeparator { }
        Item_ { text0: qsTr("Export everything…"); cmd: "everythingExport" }
        Item_ { text0: qsTr("Import everything…"); cmd: "everythingImport" }
        MenuSeparator { }
        Item_ { text0: qsTr("Export queue report…"); cmd: "report" }
        Item_ { text0: qsTr("Export diagnostic bundle…"); cmd: "diagnostics" }
        Item_ { text0: qsTr("Clean up partial files…"); cmd: "partials" }
        MenuSeparator { }
        Item_ { text0: qsTr("Quit"); keys: "Ctrl+Q"; cmd: "quit" }
    }
    Menu { title: qsTr("Queue")
        Item_ { text0: qsTr("Pause all"); cmd: "pauseAll" }
        Item_ { text0: qsTr("Resume all"); cmd: "resumeAll" }
        Item_ { text0: qsTr("Retry failed"); cmd: "retryFailed" }
    }
    Menu { title: qsTr("Help")
        Item_ { text0: qsTr("Command palette"); keys: "Ctrl+K"; cmd: "palette" ; onTriggered: root.paletteRequested() }
        Item_ { text0: qsTr("Keyboard shortcuts"); keys: "F1"; cmd: "shortcuts" }
        Item_ { text0: qsTr("Check dependencies"); keys: "F5"; cmd: "deps" }
        MenuSeparator { }
        Item_ { text0: qsTr("Check for yt-dlp update…"); cmd: "ytdlp" }
        Item_ { text0: qsTr("Check for app update…"); cmd: "appUpdate" }
        MenuSeparator { }
        Item_ { text0: qsTr("About"); cmd: "about" }
    }
}

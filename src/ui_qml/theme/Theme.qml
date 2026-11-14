pragma Singleton
import QtQuick
import MDU.Bridge

// Single source of design tokens for the whole interface.
// Colours come from the Python palette (core.constants.THEMES) through ThemeBridge,
// shape and spacing from core.design_tokens, so the widget UI and this UI never drift.
QtObject {
    id: theme

    // displayPalette eases between palettes in Python (a Behavior on a singleton QtObject crashes Qt Quick).
    readonly property var p: ThemeBridge.displayPalette
    function pick(key, fallback) { return p && p[key] !== undefined ? p[key] : fallback }

    // ---- colour roles -----------------------------------------------------------------
    property color background:        pick("background", "#100F19")
    property color surface:           pick("surface", "#1C1928")
    property color surfaceContainer:  pick("surface_container", "#211F2B")
    property color surfaceHigh:       pick("surface_high", "#2B2937")
    property color surfaceHighest:    pick("surface_highest", "#363442")
    property color primary:           pick("primary", "#D0BCFF")
    property color fgPrimary:         pick("on_primary", "#381E72")
    property color primaryContainer:  pick("primary_container", "#4F378B")
    property color fgPrimaryContainer: pick("on_primary_container", "#EADDFF")
    property color secondaryContainer: pick("secondary_container", "#4A4458")
    property color fgSecondaryContainer: pick("on_secondary_container", "#E8DEF8")
    property color tertiaryContainer:    pick("tertiary_container", "#3A3520")
    property color fgTertiaryContainer:  pick("on_tertiary_container", "#E8E3C0")
    property color text:              pick("text", "#E6E0E9")
    property color textMuted:         pick("text_muted", "#CAC4D0")
    property color outline:           pick("outline", "#938F99")
    property color outlineVariant:    pick("outline_variant", "#49454F")
    property color scrim:             pick("scrim", "#000000")
    property color success:           pick("success", "#4ADE80")
    property color warning:           pick("warning", "#FBBF24")
    property color danger:            pick("danger", "#F2B8B5")


    // Expressive accents used for status (lime / cyan / salmon family, as in LastWave).
    readonly property color accentDownloading: ThemeBridge.dark ? "#5CE1E6" : "#006874"
    readonly property color accentDone:        ThemeBridge.dark ? "#C6F135" : "#4C6600"
    readonly property color accentFailed:      ThemeBridge.dark ? "#FF8A80" : "#B3261E"

    // ---- shape & spacing (from core.design_tokens) -------------------------------------------
    readonly property var r: ThemeBridge.radius
    readonly property var s: ThemeBridge.spacing
    readonly property int radiusSm: r.sm
    readonly property int radiusMd: r.md
    readonly property int radiusLg: r.lg
    readonly property int radiusXl: r.xl
    readonly property int radiusPill: 999
    readonly property int spaceXs: sp(s.xs)
    readonly property int spaceSm: sp(s.sm)
    readonly property int spaceMd: sp(s.md)
    readonly property int spaceLg: sp(s.lg)
    readonly property int spaceXl: sp(s.xl)
    readonly property int spaceXxl: sp(s.xxl)

    // ---- type ------------------------------------------------------------------------------------
    readonly property string fontFamily: "Inter"
    // Wide geometric display face for titles (falls back to Inter when Outfit/Lexend are not installed).
    readonly property var displayFamilies: ["Outfit", "Lexend", "Inter"]
    readonly property string displayFamily: "Outfit"
    // User text-size setting (90-130 %) and density; every pixel size in the UI goes through fs().
    readonly property real fontScale: ThemeBridge.fontScale
    function fs(px) { return Math.round(px * fontScale) }
    readonly property real spaceFactor: ThemeBridge.spaceFactor
    function sp(px) { return Math.round(px * spaceFactor) }
    readonly property bool rtl: ThemeBridge.rtl
    readonly property int sizeHero: fs(40)
    readonly property string monoFamily: "JetBrains Mono"
    readonly property int sizeDisplay: fs(32)
    readonly property int sizeHeadline: fs(24)
    readonly property int sizeTitle: fs(18)
    readonly property int sizeBody: fs(14)
    readonly property int sizeLabel: fs(12)

    // ---- motion (respects reduced motion) ------------------------------------------------------
    readonly property bool reducedMotion: AccessibilityBridge.reducedMotion
    function dur(ms) { return reducedMotion ? 0 : ms }
    readonly property int durFast: dur(120)
    readonly property int durMedium: dur(240)
    readonly property int durSlow: dur(420)
    readonly property int easeStandard: Easing.OutCubic
    readonly property int easeSpring: Easing.OutBack

    // ---- effects level (rendering profile) ----------------------------------------------------------
    // ---- floating layout (nav / header / dock float above scrolling content) ---------------------
    readonly property int navWidth: 76
    readonly property int headerHeight: 84
    readonly property int dockHeight: 72
    readonly property int floatInset: 16
    readonly property bool wavy: ThemeBridge.wavyProgress

    readonly property bool dark: ThemeBridge.dark
    readonly property bool blur: ThemeBridge.blurEnabled
    readonly property bool shadows: ThemeBridge.shadowsEnabled
    readonly property bool glow: ThemeBridge.glowEnabled && !reducedMotion
    readonly property real glassOpacity: ThemeBridge.blurEnabled ? 0.72 : 0.9
}

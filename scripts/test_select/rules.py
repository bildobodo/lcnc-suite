"""The test selector's rule table (test strategy, Codex R248–R251, TS248-01).

Every changed path gets a decision: concrete test areas, the full run it
belongs to, or an explicitly named category without product tests. All
rules that match a path are UNITED; a path no rule matches selects the full
frontend AND backend run, named in the gate record — never "the core only".

A rule names:
  browser  spec names (file name without ".spec.ts") or FULL
  backend  the offline backend gate (scripts/test_suite.py --component backend)
  firefox  the Firefox core in the pinned Mozilla Firefox (step 6, plan
           vor-maschine R385: scripts/test_select/firefox.py); a core spec
           or a Firefox reference selects it too (selector.py)
  live     live checks owed before main (never run by the selector)
  none     a reason: the path carries no product test (documentation, agent
           configuration); with `final` it decides alone
  unit_only  nothing beyond the light unit set and the build
  additive   adds its selection to the rules that own a path; a path only
           additive rules match is unmatched (the fail-closed default)

The light unit set (every unit file but HEAVY_UNIT), lint and build run in
every round regardless of the table. A changed spec always runs itself and a
changed unit file always runs (selector.py adds both). An e2e helper selects
the specs that import it, a data file the specs whose declared reads
(SPEC_READS) cover it, and the heavy group runs when one of its files changed,
when `vitest list --changed` reaches one, or when a path lies under
HEAVY_DATA — all computed by selector.py.

Pure: no git, no node, no file reads at import.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

FULL = "full"

PLANE = ("plane-known-angles", "plane-current-head", "plane-guide-layout", "plane-read",
         "plane-probe", "plane-probe-layout", "plane-tool", "plane-tool-layout", "plane-draft.viewer", "select-writes")

# The eight heavy unit files: 88 % of the unit CPU time (2019 of 2291 s at
# 9d152d4e). Exact paths, checked to exist; test_select also checks that no
# other unit file is above HEAVY_THRESHOLD_MS in the recorded timings.
HEAVY_UNIT = (
    "lcnc-webui/src/viewer/collisionContacts.test.ts",
    "lcnc-webui/src/viewer/collisionRangeOracle.test.ts",
    "lcnc-webui/src/viewer/sweepShards.test.ts",
    "lcnc-webui/src/viewer/contactViewCross.test.ts",
    "lcnc-webui/src/viewer/collisionLineSample.test.ts",
    "lcnc-webui/src/viewer/collisionOracle.test.ts",
    "lcnc-webui/src/viewer/collisionBounds.test.ts",
    "lcnc-webui/src/viewer/contactViewIndexed.test.ts",
)
HEAVY_THRESHOLD_MS = 60_000

# Every place a scanned file reads from disk or runs a program (Codex R256
# TS256-02): the heavy unit files, every e2e file and every node-side module
# under src. file → (Read(the call's text, how many times, what it reads)).
# A read call the table does not name fails the guard, a named one that is
# gone or counted differently fails it too — a second unknown read is never
# covered by a first known one. `reads` None = an exception with its reason
# (a file the test itself made, the mock serving the built app).
@dataclass(frozen=True)
class Read:
    text: str
    count: int
    reads: tuple[str, ...] | None
    why: str = ""


# The FixtureFiles loader (`text:` / `bytes:` → readFileSync(ROOT/rel)) reads
# the paths collisionFixtures names; collisionBounds reads the model dirs it
# names itself. The guard extracts those literals and requires them here.
HEAVY_LOADER = (
    "examples/sim_config/machine-*/**",
    "examples/sim_config/*.ini",       # their setp lines only (collisionFixtures.iniSetp)
    "lcnc-gateway/machine/**",
)
_LOADER = Read('readFileSync(path.join(ROOT, rel)', 2, HEAVY_LOADER)
_MODEL5 = ("examples/sim_config/machine-5axis-xyzac/**",)
_MODEL_JSON = Read('readFileSync(new URL("machine.json", MODEL)', 1, _MODEL5)
_MODEL_ROUTE = 'readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL))'
_W, _E = "lcnc-webui/src/viewer/", "lcnc-webui/e2e/"

READ_SITES: dict[str, tuple[Read, ...]] = {
    _W + "collisionContacts.test.ts": (_LOADER,),
    _W + "collisionRangeOracle.test.ts": (_LOADER,),
    _W + "contactViewCross.test.ts": (_LOADER,),
    _W + "collisionOracle.test.ts": (_LOADER,),
    _W + "sweepShards.test.ts": (_LOADER,),
    _W + "collisionLineSample.test.ts": (_LOADER,),
    _W + "collisionBounds.test.ts": (
        Read('readFileSync(path.join(dir, "machine.json")', 1, HEAVY_LOADER),
        Read("readFileSync(path.join(dir, partCollisionFile(p)))", 1, HEAVY_LOADER)),
    _E + "bake-hold.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "checks-through.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "collisions.viewer.spec.ts": (
        _MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5),
        Read('readFileSync(new URL("../../scripts/test_fixtures/start_dep_payloads/e_single.msgpack"', 3,
             ("scripts/test_fixtures/start_dep_payloads/**",))),
    _E + "reach.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "reach-late-reply.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "reach-teardown.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "idle-load.viewer.spec.ts": (
        Read('readFileSync(new URL("../../scripts/test_fixtures/legacy_sim/machine-xyzacb-trsrn/machine.json"', 1,
             ("scripts/test_fixtures/legacy_sim/machine-xyzacb-trsrn/**",), "the TWP model for the ghost guard (F16)"),),
    _E + "start-believed.viewer.spec.ts": (
        Read("readFileSync(new URL(`../../scripts/test_fixtures/start_dep_payloads/", 1,
             ("scripts/test_fixtures/start_dep_payloads/**",)),),
    _E + "display-live.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "simulation-off.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "toolsetter.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 4, _MODEL5)),
    _E + "labels.viewer.spec.ts": (_MODEL_JSON, Read(_MODEL_ROUTE, 1, _MODEL5)),
    _E + "sim-panel.viewer.spec.ts": (
        Read("readFileSync(new URL(`../../scripts/test_fixtures/limit_origin_payloads/", 1,
             ("scripts/test_fixtures/limit_origin_payloads/**",)),),
    _E + "example-tool-library.spec.ts": (
        Read('readFileSync(new URL("../../examples/sim_config/tool-libraries/fusion-freecad.json"', 1,
             ("examples/sim_config/tool-libraries/**",)),
        Read('execFileSync("python3"', 1, ("lcnc-gateway/**", "examples/sim_config/tool-libraries/**"),
             "runs the gateway's import over the library")),
    _E + "probe-click.spec.ts": (
        Read('readFileSync(new URL("../../scripts/test_fixtures/probe_panel_jobs.json"', 1,
             ("scripts/test_fixtures/probe_panel_jobs.json",)),),
    _E + "freecad-import.spec.ts": (
        Read('readFileSync(new URL("../../test-fixtures/freecad/custom-native.json"', 1, ("test-fixtures/freecad/**",)),),
    _E + "macroFolder.ts": (
        Read('readFileSync(new URL("../../scripts/test_fixtures/macro_refusals.json"', 1,
             ("scripts/test_fixtures/macro_refusals.json",)),),
    _E + "http-paths.spec.ts": (
        Read('readFileSync(replay, "utf8")', 4, None,
             "this run's replay log its own worker's mock writes (the marks of both mark tests, Codex R719)"),
        Read('readFileSync(f, "utf8")', 1, None, "that log and this worker's HTTP record (step 5b), searched for the invented token"),
        Read('readFileSync(httpRecordFile()!, "utf8")', 1, None,
             "this worker's HTTP record: the page-closing marks a page.close(), reload() and goto() wrote "
             "and the page its requests name (Codex R716, merge gate mg-joint3)")),
    _E + "routeProjection.ts": (
        Read('readFileSync(new URL("../../scripts/inventory/atoms.py.json"', 1, ("scripts/inventory/atoms.py.json",),
             "the gateway's routes and settings sections — the replay's projection (step 5b)"),),
    _E + "macros.spec.ts": (
        Read("readFileSync((await download.path())!", 1, None, "a file the test downloaded itself"),),
    _E + "mock-gateway.mjs": (
        Read("readFile(f)", 1, None, "serves the built app (dist/) — the mock is central: FULL"),
        Read("existsSync(hold)", 1, None, "the isolation harness's hold file (MOCK_EXIT_HOLD_UNTIL), never set by the suite"),
        Read('readFileSync(new URL("../../scripts/inventory/atoms.py.json"', 1, ("scripts/inventory/atoms.py.json",),
             "the settings sections: a route's path parameter logged as its template unless enumerated (step 5b)")),
    _E + "jsonLines.ts": (
        Read('readFileSync(file, "utf8")', 1, None,
             "this run's replay log its own worker's mock writes, whole lines only (wholeJsonLines): e2e/test.ts "
             "reads Firefox's unload beacons through it (R385), replay-origin.spec its connections' origins"),),
    _E + "test.ts": (
        Read('readdirSync(new URL("../dist/static/", import.meta.url))', 1, None,
             "Firefox: a built stylesheet's name (dist/) — a neutral document of the mock's origin (R385)"),),
    _E + "mockFixture.ts": (
        Read("spawn(process.execPath, [MOCK_SCRIPT]", 1, ("lcnc-webui/e2e/mock-gateway.mjs",),
             "starts the worker's own mock"),
        Read("readFileSync(registryPath(slot)", 1, None, "this run's slot-owner registry (a temp file it wrote)")),
}

# Modules only tests import: a runtime walk from the app's and the workers'
# entries, with no cut, must not reach one (Codex R270) — so their unit-only
# rule can never hide a change to what runs.
RUNTIME_ENTRIES = ("main.ts", "App.vue")

# Specs only a FULL rule selects, with the reason no narrower source owns them.
FULL_ONLY = {
    "lifecycle": "the connection's lifecycle: lcncWs, the worker and ws/ — central",
    "smoke": "the app loading without a gateway: main, App and the build — central",
    "mock-baseline": "the per-worker mock's baseline reset (e2e/test.ts) — central",
    "replay-origin": "the replay's origin binding (e2e/test.ts, the mock's replay log) — central",
    "http-paths": "the replay's HTTP paths (e2e/httpRecord.ts, the mock, step 5b) — central",
    "telemetry-metrics": "the page's telemetry — stall rows, hold refusals, transport losses (ws/telemetry, "
                         "viewerPerf, stallWindow, MachineBtn's holds: P3) — central",
    "banner-abort": "the banner Abort: App's banner slot, lcncWs' per-request stop outcome, statusStore's "
                    "freshness (nostatus), the mock's withholdStatus — central",
    "preview-failed": "a failed preview attempt (M1): App's banner line and protocol entry, statusStore's "
                      "preview_failed — central",
    "preview-failed.viewer": "a failed re-parse keeps the old path stale and the simulation closed (M1, "
                             "R585 MT-I95): statusStore's preview_failed, ThreeViewer, ScrubBar — central",
    "pageRest": "the real-clock hold tests' wait for the page at rest (e2e/pageRest.ts, Codex R643): test "
                "infrastructure, no product source — a change to the helper selects it as an importer",
}

# ── Spec groups ──────────────────────────────────────────────────────────
# Every rendered surface: what any component change can move or recolour.
UI_SWEEP = ("layout", "layout-audit", "contrast", "visual", "dialogs", "help-icons", "strip-fit")
VIEWER = ("hud-tool", "bake-hold.viewer", "checks-through.viewer", "collisions.viewer", "fatpaths.viewer", "findings.viewer", "simulation-off.viewer", "display-live.viewer",
          "rapids.viewer", "reach-late-reply.viewer", "reach-teardown.viewer", "reach.viewer", "scenes.viewer", "scrub-start.viewer", "sim-panel.viewer",
          "start-believed.viewer", "program-header.viewer", "idle-load.viewer",
          "tool-shape-sim.viewer", "toolsetter.viewer", "labels.viewer", "plane-draft.viewer", "viewcube.viewer", "viewer", "frames", "status-truth")
PROGRAM = ("editor-guards", "run-hold", "safety-during-edit", "input-session",
           "keyboard-guards", "feedback-channels", "disarmed", "tabs", "select-writes",
           "sim-panel.viewer", "scrub-start.viewer", "strip-actions", "program-identity", "start-ask",
           "start-cost", "mdi-send-hold", "status-truth")
TOOLS = ("example-tool-library", "freecad-import", "tool-geometry", "tool-holder", "tool-marker",
         "tool-import", "tool-table-read", "tool-preview", "tool-edit", "tool-load", "tool-forms", "field-states")
TOOLSETTER = ("toolsetter-setup", "g30", "forms", "toolsetter.viewer", "feature-switches", "record-render")
PROBING = ("probe-click", "surface-guide", "probe-calibration", "probe-visual", "compensation", "forms", "disarmed", "tabs", "feature-switches", "settings-save",
           "record-render", "page-owners")
SETUP = ("offsets", "touchoff", "setup-gates", "setup-layout", "choices", "nine-axis", "strip-actions", "strip-render")
STRIP = ("joint-jog", "keyboard-guards", "touch-hold", "hold-stall", "hold-stall-mouse", "touch-surface", "armed", "disarmed",
         "choices", "setup-layout", "safety-during-edit", "setup-gates", "input-session", "strip-actions",
         "jog-buttons", "strip-fit", "press-release", "jog-lease", "soft-limit", "slider-touch", "slider-mouse", "status-truth", "jog-pages",
         "strip-render", "page-owners")
SETTINGS = ("forms", "devices", "appearance", "select-writes", "tabs", "disarmed", "feedback-channels",
            "keyboard-guards", "scenes.viewer", "feature-switches", "settings-save", "field-states")
MACROS = ("macros", "devices", "run-hold", "disarmed", "feature-switches")
MESSAGES = ("messages", "feedback-channels")


@dataclass(frozen=True)
class Rule:
    globs: tuple[str, ...]
    why: str
    browser: tuple[str, ...] | str = ()
    backend: bool = False
    firefox: bool = False
    live: tuple[str, ...] = ()
    none: str | None = None
    unit_only: bool = False
    final: bool = False     # a match decides alone (documentation)
    additive: bool = False  # adds to an owning rule, never owns a path alone


W = "lcnc-webui/"
S = W + "src/"


def src(*names: str) -> tuple[str, ...]:
    return tuple(S + n for n in names)


# The test-only tools' rule and its guard read ONE list (Codex R271 FI-I07):
# every file it exempts is a file the runtime walk must not reach.
TEST_ONLY_GLOBS = src("inventory/**", "controlScan.ts", "controlInventory.ts")

# Taken out of the gateway under names of their own: what they decide runs in
# the status cycle and in every start, so they owe what gateway.py owes (Codex
# R863 MT-I383, R864 Q864-1; err_notes.py has its second rule by `err_*.py`)
GATEWAY_CORE = tuple(f"lcnc-gateway/{name}.py" for name in (
    "session_caches", "jog_book", "cycle_parts", "side_read", "start_ask", "coord_basis", "hal_chain", "write_gate",
    "command_wire", "command_child", "command_writer", "serials"))

RULES: tuple[Rule, ...] = (
    # ── No product code: decides alone ───────────────────────────────────
    # (this one first: a page of the docs a test reads)
    Rule(("docs/installation.md",), "the manual installation, held against install.sh (test_install_guide.py)",
         backend=True, final=True),
    Rule(("docs/**", "*.md", "**/README.md", "subroutines/**/*.md", ".claude/**", "LICENSE",
          "NOTICE", ".gitattributes", "**/.gitignore", W + ".vscode/**", ".github/**"),
         "documentation, agent and CI configuration (CI proves itself on GitHub)",
         none="no product code", final=True),

    # ── Central: every surface or every connection depends on it ─────────
    Rule(src("style.css", "assets/**", "main.ts", "settingsMigration.ts", "App.vue", "pageLayout.ts", "pageBulkReads.ts", "lcncWs.ts", "wsWorker.ts",
             "lcncApi.ts", "auth.ts", "connKey.ts", "ws/**", "modalRegistry.ts",
             "DialogFrame.vue", "TabNav.vue", "TabPanel.vue", "tabIds.ts", "ChoiceGroup.vue",
             "MachineChoice.vue", "choiceGroup.ts", "btnHint.ts", "FloatingOverlays.vue",
             "gateExplain.ts", "useNumberKeypad.ts", "inputSession.ts", "NumberKeypadStrip.vue",
             "TextKeypadStrip.vue", "textKeyboardPages.ts", "mathEval.ts", "Btn.vue",
             "MachineBtn.vue", "holdGesture.ts", "holdFill.ts", "MachineInput.vue", "MachineToggle.vue", "MachineSlider.vue", "sliderGesture.ts",
             "MachineSelect.vue", "MachineRadio.vue", "MachineColor.vue", "Gate.vue",
             "permissions.ts", "machineControls.ts",
             "actionAdmission.ts", "lcnc.ts", "defaults.ts", "settingsSaveStatus.ts", "sectionSave.ts", "confirmedSaves.ts", "fieldState.ts", "textEntry.ts", "RadioGroup.vue",
             "deviceToken.ts", "DisplayPart.vue", "displayGuard.ts", "machineState.ts", "simShown.ts", "features.ts",
             "statusWatch.ts", "statusText.ts", "commandDirection.ts", "jogEvidence.ts", "pressGesture.ts",
             "format.ts", "useAxes.ts", "useKeyboardShortcuts.ts", "touchDetect.ts", "focusModality.ts", "previewValidity.ts", "releaseClick.ts", "jogLease.ts",
             "sidePaneNarrow.ts", "stickyHead.ts", "scrollFade.ts", "helpPlacement.ts",
             "HelpIcon.vue", "FormField.vue", "MoreMenu.vue", "DetailsPopover.vue",
             "useMediaMql.ts", "flashClock.ts", "useDialogState.ts",
             "dragScroll.ts", "clientDiag.ts", "wakeLock.ts", "StatsDonut.vue", "stopOutcome.ts",
             "guidedMarks.ts", "actionTelemetry.ts"),
         "central: every surface, every dialog or every connection depends on it",
         browser=FULL, firefox=True),
    Rule(src("storeModel.ts", "storeRule.cases.json"),
         "the settings store's rule as the unit tests model it, and the cases the gateway's own store plays too "
         "(test_store_rule.py): no page loads them", backend=True),
    Rule(src("macroFiles.ts", "runBasis.ts", "previewWait.ts", "viewerPerf.ts", "stallWindow.ts", "viewer/eventIndex.ts",
             "viewer/driftWait.ts", "coordBasisView.ts", "surfaceMap.ts", "scanRun.ts", "compAsk.ts",
             "viewer/kinematics.ts", "viewer/kins.ts", "viewer/partFrame.ts",
             "viewer/tloEvents.ts", "viewer/wcsEpochs.ts"),
         "the connection's status and bulk path (lcncWs, ws/statusStore, ws/bulkData) "
         "imports it: every status-driven surface (graph.py)",
         browser=FULL),
    Rule((W + "index.html", W + "package.json", W + "package-lock.json", W + ".npmrc",
          W + "vite.config.ts", W + "viteHttpRestartPing.ts", W + "vitest.config.ts",
          W + "tsconfig.json", W + "tsconfig.app.json", W + "playwright.config.ts",
          W + "playwright.select.config.ts", W + "playwright.gate.config.ts", W + "e2e/mock-gateway.mjs",
          W + "e2e/ctl.ts", W + "e2e/layout-fixtures.ts", W + "e2e/layout-audit.ts",
          W + "e2e/test.ts", W + "e2e/mockFixture.ts", W + "e2e/mockSlot.mjs", W + "e2e/mockSlot.d.mts",
          W + "e2e/unloadReceipts.ts", W + "e2e/programFixture.ts"),
         "build, test configuration or the shared mock and fixtures",
         browser=FULL, firefox=True),
    Rule((W + "playwright.firefox.config.ts", W + "e2e/firefox.json", W + "e2e/firefox-core.json",
          W + "e2e/firefox-unload.guard.ts"),
         "the Firefox core's config, pin, set and the unload guard (Codex R386 VM-I25): its own step "
         "(plan vor-maschine R385), no Chromium spec reads them", firefox=True),
    Rule((W + "eslint.config.js",), "lint configuration: lint runs in every round",
         none="lint runs in every round"),
    Rule((W + "e2e-proof/**", W + "playwright.proof.config.ts"),
         "the per-worker mock's isolation harness: run by scripts/test_select/proof_harness.py at the "
         "package's acceptance, never by the suite or a gate", none="a proof harness, not a suite test", final=True),
    Rule((W + "scripts/**", W + "tsconfig.test.json", W + "tsconfig.node.json"),
         "node-side tests, configs and tools: type-checked by the build, never in the bundle",
         unit_only=True),
    Rule(src("testGlobals.ts", "testStatus.ts", "shims.d.ts"),
         "types and unit-test globals: the build and the light unit set cover them",
         unit_only=True, final=True),
    Rule(TEST_ONLY_GLOBS,
         "test-only tools — the function inventory's adapters, the template scan and the disarmed "
         "inventory: no app or worker runtime import reaches them (TEST_ONLY, the graph guard); "
         "the light unit set runs their tests in every round",
         unit_only=True, final=True),

    # ── Every component and every module it uses: its rendered surface ───
    Rule((S + "**/*.vue", S + "**/*.ts"),
         "a component, or a module a component renders through: every rendered surface",
         browser=UI_SWEEP, additive=True),

    # ── Areas ────────────────────────────────────────────────────────────
    Rule(src("GcodePanel.vue", "CodeEditor.vue", "codeGlide.ts", "trackHighlight.ts",
             "gcodeHighlight.ts", "gcodeCmLanguage.ts", "gcodeRfl.ts", "subRows.ts",
             "runBasis.ts", "useMdiHistory.ts", "limitMarks.ts", "toolMarks.ts"),
         "the program panel, its editor and the run", browser=PROGRAM),
    Rule(src("startCheck.ts", "startAttempt.ts", "StartCheckDialog.vue"),
         "the start question (start message): every start from idle — the buttons, Space, the gamepad, "
         "run from line — its one attempt and its dialog, held through the press",
         browser=PROGRAM + ("dialogs", "press-release", "touch-hold")),
    Rule(src("FileBrowser.vue", "fileRows.ts", "browseFailure.ts", "download.ts"),
         "the file browser: programs, macros and tool import",
         browser=PROGRAM + ("file-browser", "macros", "tool-import", "example-tool-library")),
    Rule(src("GcodeReferenceDialog.vue", "gcodeRefView.ts", "gcodeReference.ts"),
         "the G-code reference", browser=("gcode-reference", "editor-guards")),
    Rule(src("MessagesDialog.vue", "messageView.ts"), "the message center", browser=MESSAGES),
    Rule(src("ProbePanel.vue", "probeFields.ts", "probeViews.ts", "probeVars.ts",
             "CornerGlyph.vue", "axisColors.ts", "calibrationView.ts", "probeMachine.ts",
             "probeJob.ts", "ProbeSettings.vue", "surfaceMapView.ts",
             "surfaceGuide.ts", "surfaceGrid.ts", "surfaceProgram.ts", "surfaceCoverage.ts", "surfaceKept.ts", "SurfaceGuide.vue",
             "GridPicture.vue", "GuideScene.vue", "guideHeights.ts", "GuideGlyph.vue", "JobGlyph.vue", "ToolGlyph.vue"),
         "the probing panel and its glyphs", browser=PROBING, firefox=True,
         live=("probe-live",)),
    Rule(src("planeGuide.ts", "planeGuideStatus.ts", "planeGuideStore.ts", "planePlan.ts", "planeAngles.ts",
             "planeGraphic.ts", "planeProbe.ts", "PlaneGuide.vue", "PlaneScene.vue", "PlaneMotionScene.vue", "PlaneToolScene.vue", "PlaneProbe.vue", "PlaneProbePicture.vue"),
         "plane guide: publication-bound steps, free target preview and gateway recovery",
         browser=PROBING + ("setup-gates",) + PLANE, firefox=True),
    Rule(src("planeGuide.ts", "planeGuideStatus.ts"),
         "the viewer also reads the plane's status and geometry; UI-only guide changes keep their narrower rule",
         browser=VIEWER),
    Rule(src("CompAskDialog.vue"),
         "the compensation's question at a tool change, a program's end and an abort (surface map stage 2)",
         browser=("compensation", "dialogs")),
    Rule(src("ToolsetterSettings.vue", "toolsetterSetup.ts", "toolsetterVars.ts",
             "g30Form.ts", "g30Shared.ts", "toolsetterState.ts"),
         "the toolsetter form and G30", browser=TOOLSETTER, live=("toolsetter-readback",)),
    Rule(src("ToolTablePanel.vue", "ToolPreview.vue", "toolHolder.ts",
             "toolImportSummary.ts", "toolPreviewNotice.ts", "toolUnits.ts", "toolTableRead.ts",
             "ToolLoadDialog.vue", "toolLoad.ts"),
         "the tool table, import and preview (toolTableRead: the read's epoch and proof, P6 tool files read; "
         "toolLoad: the load of the table file, TF-2)",
         browser=TOOLS),
    Rule(src("HudToolDetails.vue", "hudTool.ts", "toolTypes.ts"),
         "the HUD's tool details (speeds plan S3: the Tool section left the strip) and the ONE tool type labels "
         "they show: the tool table read, the details' offset row the toolsetter viewer spec reads, the HUD's fit",
         browser=TOOLS + VIEWER + ("toolsetter.viewer",)),
    Rule(src("toolGeometry.ts", "toolDrawing.ts"), "tool geometry: the table's preview and the 3D tool",
         browser=TOOLS + VIEWER),
    Rule(src("toolTable.ts", "toolTableStore.ts", "toolTableRead.ts", "toolLibrary.ts", "toolForm.ts", "toolShapeRecord.ts"),
         "the one tool table reader, the library's forms and the simulation's evidence of it (P6-c): the Tools tab, "
         "the HUD's tool details, the simulation beside a held library", browser=TOOLS + VIEWER),
    Rule(src("toolShapeCache.ts"), "the simulation's shape drawings (P6-c): nothing shows them before bell 2", browser=VIEWER),
    Rule(src("OffsetPanel.vue", "offsetRows.ts", "useTouchoffMath.ts", "SetupStrip.vue",
             "SetupActions.vue", "SetupIcon.vue", "setupLayout.ts"),
         "offsets, touch-off and the Setup section", browser=SETUP,
         live=("twp-buttons",)),
    Rule(src("wcs.ts", "twpPose.ts"), "fixtures and the plane pose: Setup, the viewer and the surface map's Zero step",
         browser=SETUP + VIEWER + PROBING + PLANE, live=("twp-buttons",)),
    Rule(src("JogStrip.vue", "jointJog.ts", "jogGesture.ts", "useJogPointers.ts",
             "SafetyStrip.vue", "SafetyInfo.vue", "safetyFold.ts", "SpeedsStrip.vue", "RateRow.vue", "pendingRate.ts", "overrideRate.ts",
             "SpindleStrip.vue", "rpmPreselect.ts", "preselections.ts"),
         "the strip's machine controls", browser=STRIP, live=("twp-buttons",)),
    # the gamepad's jog gestures: its leases, its stops and the one jog
    # admission it asks (P1b, SL — Codex R542 (c))
    Rule(src("useGamepad.ts"), "the gamepad's jog gestures", browser=STRIP),
    Rule(src("SettingsPanel.vue", "DevicesSettings.vue", "otherDevices.ts", "GamepadTab.vue", "GamepadActionOptions.vue", "GamepadLiveInput.vue",
             "GamepadMapWizard.vue", "gamepadProfile.ts", "useGamepad.ts", "KeyboardTab.vue",
             "HalshowTab.vue", "DebugTab.vue", "viewerLayerGroups.ts", "viewerSection.ts", "cameraCard.ts"),
         "the settings tabs", browser=SETTINGS),
    Rule(src("MacrosPanel.vue", "MacroBar.vue", "macroBar.ts", "macroFiles.ts",
             "macroHeader.ts", "macroParams.ts", "macroTemplate.ts", "useMacros.ts"),
         "macros", browser=MACROS, live=("macro-live",)),
    Rule(src("ThreeViewer.vue", "ViewCube.vue", "ScrubBar.vue", "SimPanel.vue",
             "simPanelStore.ts", "simMode.ts", "CameraPip.vue", "cameraView.ts", "cameraCard.ts", "viewer/**",
             "previewWorker.ts", "previewDecode.ts", "edgeWorker.ts", "viewerPerf.ts",
             "geometryCache.ts"),
         "the viewer, the preview and the simulation (the HUD: its tool line, details and fold — speeds plan S3)",
         browser=VIEWER + ("layout",)),
    Rule(src("previewWorker.ts", "previewDecode.ts"), "the preview's decode",
         live=("live-twp",)),
    # CAM: the camera picture's request, its one line and its retries — the
    # camera spec runs in the Firefox core too (plan v2 §5.4, v3 §3)
    Rule(src("CameraPip.vue", "cameraView.ts", "cameraCard.ts"),
         "the camera picture: its request, its line, its retries; the tab's own card (place, size, open)",
         browser=("camera", "feature-switches"), firefox=True, live=("camera-machine",)),

    # ── Modules several areas render through (graph.py names them) ───────
    Rule(src("axisColors.ts", "viewer/labelFont.ts"), "axis colours and the label font: probing glyphs and the viewer",
         browser=PROBING + VIEWER),
    Rule(src("viewerLayerGroups.ts"), "the layers a machine can use: Settings → Layers and what the viewer draws "
         "(machineCapsOf / layerAvailable)", browser=SETTINGS + VIEWER + ("layout",)),
    Rule(src("codeGlide.ts", "trackHighlight.ts", "limitMarks.ts", "toolMarks.ts"),
         "the running line and the marks: the code panel and the Sim tab", browser=PROGRAM + VIEWER),
    Rule(src("download.ts"), "a file saved: programs, macros, tool tables", browser=PROGRAM + MACROS + TOOLS),
    Rule(src("viewer/steps.ts"), "work in counted steps: the contact view and the tool drawings", browser=TOOLS + VIEWER),
    Rule(src("gcodeRefView.ts", "gcodeReference.ts"), "the reference opened from the code panel",
         browser=PROGRAM),
    Rule(src("g30Shared.ts", "toolHolder.ts", "toolUnits.ts", "viewer/toolOffsetState.ts"),
         "tool and G30 values the 3D view draws (the offset state: the HUD's warning line and tool details, the surface guide's Cut step)",
         browser=TOOLS + TOOLSETTER + VIEWER + PROBING + ("setup-gates",) + PLANE),
    Rule(src("ToolGlyph.vue"), "the shared spindle glyph also appears in Plane Setup",
         browser=PLANE),
    Rule(src("probeFields.ts", "toolsetterSetup.ts", "toolsetterVars.ts", "toolDrawing.ts",
             "toolForm.ts", "toolLibrary.ts", "toolShapeRecord.ts", "toolTable.ts", "toolTableRead.ts",
             "toolTableStore.ts", "viewer/steps.ts"),
         "Plane Setup uses the existing toolsetter job and shared tool table, including their transitive readers",
         browser=PROBING + ("setup-gates",) + PLANE, additive=True),
    Rule(src("toolsetterSetup.ts", "toolsetterVars.ts", "probeFields.ts"),
         "the toolsetter's values: the form, the measure from the table, run from line, the setter in 3D",
         browser=TOOLSETTER + TOOLS + PROGRAM + VIEWER + PROBING),
    # P2: the form's set-up rule IS the gateway's (toolsetter_rules.py) — one
    # contract file, held by a vitest and a backend test
    Rule(src("toolsetterRules.contract.json"),
         "the toolsetter rule shared with the gateway (program starts apply the section)",
         browser=TOOLSETTER, backend=True),
    Rule(src("viewer/activeFixtureFrame.ts", "viewer/programZero.ts", "viewer/twpPlaneFrame.ts"),
         "the work frame: the viewer's marker and the Setup section", browser=VIEWER + SETUP),
    Rule(src("viewer/colourMath.ts", "viewer/customContrast.ts", "viewer/palette.ts",
             "viewer/palettePairs.ts", "viewer/viewerPalette.ts"),
         "the viewer's colours and their settings", browser=VIEWER + SETTINGS),

    # ── Outside the frontend ─────────────────────────────────────────────
    Rule(("lcnc-gateway/**",), "the gateway: the browser suite runs against the mock",
         backend=True),
    Rule(("lcnc-gateway/plane_setup.py", "lcnc-gateway/plane_head.py", "lcnc-gateway/gw_plane.py",
          "lcnc-gateway/test_plane_*.py", "scripts/twp_setup_native.py"),
         "guided plane definition and staged head orientation: pure geometry, current admission and abort",
         backend=True, browser=SETUP, live=("live-twp", "twp-buttons")),
    Rule(("lcnc-gateway/command_policy.py", "lcnc-gateway/gateway.py", "lcnc-gateway/features.py",
          "lcnc-gateway/arming.py", "lcnc-gateway/jog_lease.py", "lcnc-gateway/soft_limit.py",
          "lcnc-gateway/command_lock.py", "lcnc-gateway/rotary_sides.py", "lcnc-gateway/gw_*.py",
          "lcnc-gateway/err_notes.py", *GATEWAY_CORE),
         "command admission: the motion buttons (a write's right, the command lock, the jog lease and the "
         "soft-limit move-off too)",
         live=("twp-buttons",)),
    Rule(("lcnc-gateway/gateway.py", "lcnc-gateway/gw_*.py", *GATEWAY_CORE,
          "lcnc-gateway/status_runtime.py",
          "lcnc-gateway/ws_fanout.py", "lcnc-gateway/hal_*.py", "lcnc-gateway/session_bind.py",
          "lcnc-gateway/lcnc_trace.py", "lcnc-gateway/err_*.py", "lcnc-gateway/stallnote.py",
          "lcnc-gateway/native/stallnote.c", "examples/sim_config/hallib/lcnc_webui.hal"),
         "the status loop and the safety chain (lcnc_trace: every process's console and crash hooks; "
         "err_*: the message reader, its stream and the write admission — F-FLOOD; stallnote: the notes the "
         "heartbeat loop and the command thread leave — M9)",
         live=("perf-matrix",)),
    Rule(("scripts/twp_*_check.py", "scripts/test_support/err_observer.py"),
         "the TWP drivers and the message observer they read LinuxCNC's messages from (F-FLOOD MT528-05)",
         backend=True, live=("live-twp", "twp-buttons")),
    Rule(("lcnc-gateway/gcode_*.py", "lcnc-gateway/bulk_pipeline.py", "lcnc-gateway/calc_lifetime.py",
          "lcnc-gateway/native_*_probe.py"),
         "the parse and its native parity", live=("live-twp",)),
    Rule(("lcnc-gateway/gcode_*.py", "lcnc-gateway/native_start_probe.py", "scripts/gen_start_dep_payloads.py",
          "scripts/test_fixtures/start_dep_payloads/**"),
         "what the parse writes and the committed payloads the client and page guards read: the backend's "
         "freshness guard writes P6-a's again from the worker under test and compares the bytes "
         "(test_start_dep_worker TestTheBelievedStartPayloadsAreFresh, Codex R459)", backend=True),
    Rule(("lcnc-gateway/file_listing.py", "lcnc-gateway/tool_files.py"),
         "what the file browsers list and find", browser=("file-browser",), backend=True),
    Rule(("lcnc-gateway/macro_files.py",), "macro files", live=("macro-live",)),
    Rule(("lcnc-gateway/camera_source.py", "lcnc-gateway/camera_broker.py", "lcnc-gateway/camera_fixture.py"),
         "the camera source, its slot and the stream response (CAM): owed on the machine — kiosk F5, the "
         "bridge's power cycle, the gateway's CPU", backend=True, live=("camera-machine",)),
    Rule(("lcnc-gateway/cal_runs.py", "lcnc-gateway/probe_book.py", "lcnc-gateway/probe_routines.py",
          "scripts/gen_probe_routines.py"),
         "the probe calibration's runs and the probing parameters' booking (P5)", backend=True,
         live=("probe-live",)),
    Rule(("examples/**",), "the shipped examples: backend, models, var files",
         backend=True),
    Rule(("examples/sim_config/*/*.var",), "a shipped var file: the probe numbers",
         live=("probe-live",)),
    Rule(("subroutines/**",), "the bundled routines", backend=True,
         live=("probe-live", "toolsetter-readback")),
    Rule(("scripts/**",), "scripts and their tests ride the backend gate", backend=True),
    Rule(("scripts/fetch_firefox.py", "scripts/test_select/firefox.py"),
         "the Firefox core's fetch and runner: the step itself too (R385)", firefox=True, additive=True),
    Rule(("ruff.toml",), "the Python lint's files and rules: the backend gate's ruff step (issue #36)",
         backend=True),
    Rule(("pyrightconfig.json", "typings/**"),
         "the type check's files and the LinuxCNC stubs: the backend gate's pyright step (package 2)",
         backend=True),
    Rule((W + "package.json", W + "package-lock.json"),
         "the pyright pin lives here: the backend gate's type check too (package 2)", backend=True),
    Rule(("test-fixtures/**",), "fixtures of the tool import", backend=True),
    Rule(("lcnc-suite", "install.sh", "restart.sh", "kill.sh"),
         "the launcher and the install scripts", backend=True, live=("perf-matrix",)),
)


# ── Globs ────────────────────────────────────────────────────────────────
def glob_re(glob: str) -> re.Pattern[str]:
    """`**` crosses directories, `*` and `?` stay inside one; anchored."""
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


_COMPILED: dict[str, re.Pattern[str]] = {}


def matches(glob: str, path: str) -> bool:
    pat = _COMPILED.get(glob)
    if pat is None:
        pat = _COMPILED[glob] = glob_re(glob)
    return pat.match(path) is not None


@dataclass
class Decision:
    """What one changed path selects; the union of every matching rule."""
    path: str
    rules: list[str] = field(default_factory=list)
    browser: set[str] = field(default_factory=set)
    browser_full: bool = False
    backend: bool = False
    heavy: bool = False
    firefox: bool = False
    live: set[str] = field(default_factory=set)
    none: str | None = None
    unmatched: bool = False


def decide(path: str, rules: tuple[Rule, ...] = RULES) -> Decision:
    d = Decision(path)
    owned = False
    for rule in rules:
        if not any(matches(g, path) for g in rule.globs):
            continue
        if rule.final:
            d.rules, d.none, d.backend = [rule.why], rule.none, rule.backend
            return d
        d.rules.append(rule.why)
        owned |= not rule.additive
        if rule.browser == FULL:
            d.browser_full = True
        else:
            d.browser.update(rule.browser)
        d.backend |= rule.backend
        d.firefox |= rule.firefox
        d.live.update(rule.live)
    if not owned:
        d.unmatched = True     # fail closed: the full frontend and backend runs
        d.browser_full = d.backend = d.heavy = True
    return d

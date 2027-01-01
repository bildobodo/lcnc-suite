// The control inventory (button gates BG-01, Codex R202–R204, package C):
// every control a DISARMED client can operate, what it does and why that
// needs no arm. Since package C there is no outer `armed` fieldset; the
// scan (controlScan.ts) finds each control whose own gate and every Gate
// around it in its file open without arm, and controlInventory.test.ts
// fails on a control missing here, on an entry the scan no longer finds,
// and on a category outside this list. A PROTECTED effect — a machine
// command, a file, macro or tool-table write, a protected settings section
// — is never a category: such a control takes an armed gate (catalog or
// an inner <Gate>) and drops out of the scan.
//
// Key: `file|component:entry|handlers` (controlScan.ts), no line numbers.

export type ControlCategory =
  /** closes, cancels, navigates, opens a view or a help — no effect beyond the screen */
  | "nav"
  /** client-local state: a filter, a sort, a selection, an input helper's
   *  key, a preselection for the NEXT command (BG-05) */
  | "local"
  /** reads from the gateway: a listing, a download, a retry, a preview */
  | "read"
  /** writes a section of THIS browser's own DEVICE profile (display /
   *  viewer / panels / camera, the macro bar, the simulation switch, its
   *  name, its reset) — free (operator Q2, OP3; settings split R335) */
  | "display"
  /** edits or discards a local draft (an editor, a dialog's own fields);
   *  committing it is gated elsewhere */
  | "draft"
  /** a stop: open without arm (BG-08 / BG-18) — the backend's state decides */
  | "stop"
  /** the recovery's first steps: Arm, E-Stop, the trip acknowledgement */
  | "recovery"
  /** a diagnostic with no machine, file or settings effect */
  | "diagnostic"
  /** not a catalog control: its handler re-checks the gate and says why */
  | "gatedInHandler"
  /** a hidden control only a gated opener reaches */
  | "openerGated"
  /** an inner Gate whose gate depends on the target (armed for a protected one) */
  | "dynamicGate"
  /** a catalog component's own element: disabled by its catalog gate */
  | "internal";

export const CONTROL_INVENTORY: Record<string, readonly [ControlCategory, string]> = {
  // Opening Align or Upright reads twp_orient_plan / twp_upright_plan (always / read-only): one
  // current solve, no set_mode, synch, MDI or saved plan. That read requires
  // no arm. Only the separate planeAlign hold can start the admitted motion.
  "SetupStrip.vue|MachineBtn:guideNext|@click=emit('planeSetup')":
    ["nav", "opens the plane guide in the side pane; sends no machine command"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=emit('close')":
    ["nav", "returns to the existing side tab, preserving the local choices"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=choose(method.id)":
    ["local", "selects a plane method; its define and motion actions have their own gates"],
  "PlaneGuide.vue|MachineSelect:tabSelect|@update:model-value=chooseSelected":
    ["local", "the same method choice in a narrow or shallow pane; at most a free read-only target preview"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=reviewAgain":
    ["nav", "opens the face review without discarding the gateway's saved restoration"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=useExisting":
    ["local", "binds an operator choice to the already read plane; no write or motion"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=beginReplacement":
    ["local", "opens the replacement draft; only Define sends the separate gated command"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=emit('openTab', 'offsets')":
    ["nav", "opens Work Offsets; no automatic touch-off or fixture selection"],
  "PlaneGuide.vue|MachineBtn:{datumWhy && readAvailable ? 'coordRead' : 'guideNext'}|@click=keep":
    ["dynamicGate", "proved G54 is a local choice; an unread datum uses coordRead/parameterRead with arm, rechecked by fire and the gateway"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=emit('openTab', 'tools')":
    ["nav", "opens Tools without changing or measuring a tool"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=emit('openTab', 'gcode')":
    ["nav", "opens Program; never starts a program"],
  "PlaneGuide.vue|MachineSelect:tabSelect|@update:model-value=chooseTool":
    ["local", "selects a cutter from the shared table; only the held toolMeasure action starts a change"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=useCurrentTool":
    ["local", "confirms the current cutter only with known applied length and a fresh settled plane basis; no write or motion"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=openStep('ready')":
    ["nav", "opens Ready without sending or starting a program"],
  "PlaneGuide.vue|MachineBtn:guideNext|@click=openStep(afterAlignment)":
    ["nav", "continues after an already confirmed alignment; opening the next step sends no motion or definition"],
  "PlaneProbe.vue|MachineBtn:{face ? 'planeDefine' : keepZ && keepXY ? 'guideNext' : 'planeRestore'}|@click=finish":
    ["dynamicGate", "all KEEP binds only the already confirmed plane; define/commit use the existing backend gates, and require later complete read-back"],
  // ── App.vue ──
  "App.vue|MachineBtn:abort|@click=fire({ cmd: 'abort' }, 'abort')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  "CompAskDialog.vue|MachineBtn:abort|@click=emit('abort')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  "App.vue|MachineBtn:bannerAbort|@click=pressBannerAbort @keydown=onStopKeyRepeat":
    ["stop", "the banner Abort: a stop, open in every client state (central Abort) — its own request answers at the button"],
  "App.vue|MachineBtn:bannerAck|@click=acknowledgeSafetyTrip":
    ["recovery", "acknowledges a safety trip: the first step of the recovery, before Arm (the gateway refuses Arm until it)"],
  "App.vue|MachineBtn:bannerAction|@click=openMessages":
    ["nav", "the banner's messages / page refresh"],
  "App.vue|MachineBtn:bannerAction|@click=reloadPage":
    ["nav", "the banner's messages / page refresh"],
  "App.vue|MachineBtn:dialogCancel|@click=cancelCompToggle":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|MachineBtn:dialogCancel|@click=clearMessagesAsk = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|MachineBtn:dialogCancel|@click=macroParamDialog = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|MachineBtn:dialogCancel|@click=settingsDiscard = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|MachineBtn:dialogCancel|@click=showShutdownConfirm = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|MachineBtn:dialogCancel|@click=tabLeaveAsk = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|MachineBtn:dialogDanger|@click=clearAllMessages(); clearMessagesAsk = false":
    ["local", "clears this tab's message protocol (per-tab history)"],
  "App.vue|MachineBtn:dialogDanger|@click=confirmSettingsDiscard":
    ["draft", "discards the open settings draft"],
  "App.vue|MachineBtn:dialogDanger|@click=confirmTabLeave":
    ["draft", "leaves a tab and discards its local edit"],
  "App.vue|MachineBtn:fileBrowse|@click=toolTableRef?.openLoad()":
    ["read", "compares the tool table file with LinuxCNC's and opens the dialog: a read, sends nothing (the request is toolTableWrite, TF-2)"],
  "App.vue|MachineBtn:fileBrowse|@click=toolTableRef?.toggleImportBrowser()":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "App.vue|MachineBtn:fileBrowse|@click=toolTableRef?.uploadLibrary()":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "App.vue|MachineBtn:fileDownload|@click=toolTableRef?.downloadTable()":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "App.vue|MachineBtn:headerIcon|@click=messagesDialogOpen ? closeMessages() : openMessages()":
    ["nav", "a header icon: messages, settings, reference, fullscreen — navigation"],
  "App.vue|MachineBtn:headerIcon|@click=openDialog('settings')":
    ["nav", "a header icon: messages, settings, reference, fullscreen — navigation"],
  "App.vue|MachineBtn:headerIcon|@click=openGcodeRef()":
    ["nav", "a header icon: messages, settings, reference, fullscreen — navigation"],
  "App.vue|MachineBtn:headerIcon|@click=showShutdownConfirm = true":
    ["nav", "opens the Shut down confirmation; its Shut down button is `shutdown` (armed) and the gateway requires arm"],
  "App.vue|MachineBtn:headerIcon|@click=toggleFullscreen":
    ["nav", "a header icon: messages, settings, reference, fullscreen — navigation"],
  "App.vue|MachineInput:mdiText|@keydown=onMdiKeydown v-model=mdiText":
    ["draft", "the MDI line is a draft (BG-05); Enter sends only under `ready` (canSend) — refused, the text stays"],
  "App.vue|MachineSelect:tabSelect|v-model=probeView":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "App.vue|div|@click=mdiText = entry.text":
    ["draft", "puts a history entry into the MDI line's draft (sending is `ready`)"],
  "App.vue|div|@click=openMessages":
    ["nav", "the banner text opens the message center"],
  // ── Btn.vue ──
  "Btn.vue|button|":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── CameraPip.vue ──
  "CameraPip.vue|MachineBtn:close|@click.stop=close":
    ["display", "the camera picture-in-picture: position, size, minimize, close — the free `camera` section"],
  "CameraPip.vue|MachineBtn:windowToggle|@click.stop=toggleMinimize":
    ["display", "the camera picture-in-picture: position, size, minimize, close — the free `camera` section"],
  "CameraPip.vue|div|@pointerdown=onDragStart":
    ["display", "the camera picture-in-picture: position, size, minimize, close — the free `camera` section"],
  "CameraPip.vue|div|@pointerdown=onResizeStart":
    ["display", "the camera picture-in-picture: position, size, minimize, close — the free `camera` section"],
  // ── ChoiceGroup.vue ──
  "ChoiceGroup.vue|MachineChoice:{o.gate}|@choose=el => choose(o, el)":
    ["internal", "each option carries its own catalog gate (task mode: modeSelect/idle, frame: jogFrame/planeFrame, WCS: wcsSelect/probe; the jog step and the jog page: jogIncrement, jogPage, free preselections)"],
  // ── DebugTab.vue ──
  "DebugTab.vue|MachineBtn:inline|@click=downloadTimingCsv":
    ["read", "downloads the timing CSV: reading"],
  "DebugTab.vue|MachineBtn:inline|@click=resetTimingStats":
    ["local", "clears the tab's own timing statistics"],
  "DebugTab.vue|MachineBtn:inline|@click=toggleTimingLog":
    ["diagnostic", "the gateway's timing log on/off: a diagnostic file in the log dir — no machine, file or settings effect"],
  // ── CodeEditor.vue ──
  "CodeEditor.vue|div|@pointerup=onPointerUp":
    ["local", "opens the on-screen keyboard on the editor (an input helper, found by the scan since R213 BG-30); the text is the owner's draft, its save is gated"],
  // ── RateRow.vue ──
  "RateRow.vue|MachineBtn:jogSpeedReset|@click=onReset":
    ["local", "returns a jog speed preselection to its default (BG-05): no command; a running jog keeps its start values"],
  "RateRow.vue|MachineBtn:jogSpeedStep|@click=press(-1) @keydown=noRepeat":
    ["local", "lowers a jog speed preselection one step (BG-05): no command; a running jog keeps its start values"],
  "RateRow.vue|MachineBtn:jogSpeedStep|@click=press(1) @keydown=noRepeat":
    ["local", "raises a jog speed preselection one step (BG-05): no command; a running jog keeps its start values"],
  "RateRow.vue|MachineSlider:{gate}|@commit=onCommit @draft=onDraft":
    ["internal", "each row's slider carries its own catalog gate: a jog speed (jogSpeed) is a free preselection (BG-05); an override (feed / spindle / rapidOverride) is gated `override` and sits in SpeedsStrip's <Gate gate=\"override\">"],
  // ── StartCheckDialog.vue ──
  "StartCheckDialog.vue|MachineBtn:dialogCancel|@click=emit('cancel')":
    ["nav", "closes the start question: the start is not sent (its action is under the run / step Gate)"],
  // ── DetailsPopover.vue ──
  "DetailsPopover.vue|MachineBtn:{props.type}|@click=toggle @pointerdown=onPointerDown":
    ["nav", "opens a details card (detailsIcon / headerIcon): reading"],
  // ── DialogFrame.vue ──
  "DialogFrame.vue|MachineBtn:close|@click=requestClose('x')":
    ["nav", "a dialog's X: closing never needs arm (BG-16 — a dialog open at a disarm must close)"],
  "DialogFrame.vue|div|@click.self=requestClose('backdrop')":
    ["nav", "the backdrop: closes by the dialog kind's ONE close policy (a form ignores it) — a close, never an action (found since R213 BG-30)"],
  // ── FileBrowser.vue ──
  "FileBrowser.vue|MachineBtn:inline|@click=browse(subdir.split('/').slice(0, -1).join('/'))":
    ["read", "folder navigation / retry: reading (BG-02)"],
  "FileBrowser.vue|MachineInput:search|v-model=search":
    ["local", "chooses among the listed files"],
  "FileBrowser.vue|button|@click=sortBy(k.key)":
    ["local", "the list's order, kept with this device's display settings (panels)"],
  "FileBrowser.vue|MachineBtn:retry|@click=again":
    ["read", "folder navigation / retry: reading (BG-02)"],
  "FileBrowser.vue|button|@click=select(entry) @pointerdown=entry.type === 'file' && fileBlock && explainAt($event, fileBlock) :disabled=busy || (entry.type === 'file' && !!fileBlock)":
    ["gatedInHandler", "a folder row browses (reading, BG-02); a FILE row carries the parent's gate (fileGate: Program `setup` load, Tools a free preview) — disabled with its reason, select() re-checks"],
  // ── FloatingOverlays.vue ──
  "FloatingOverlays.vue|button|@click=inputGlyph.open?.() @pointerdown.prevent=":
    ["local", "the keyboard glyph opens the focused field's input helper; the field's own gate decides what its confirm may do"],
  // ── GamepadMapWizard.vue ──
  "GamepadMapWizard.vue|MachineBtn:dialogCancel|@click=emit('cancel')":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GamepadMapWizard.vue|MachineBtn:inlineMd|@click=requestRestart":
    ["local", "the mapping wizard: start over (its Save is dialogSettingConfirm, armed)"],
  "GamepadMapWizard.vue|MachineBtn:inlineMd|@click=skip":
    ["local", "the mapping wizard: skip a step (its Save is armed)"],
  // ── GamepadTab.vue ──
  "GamepadTab.vue|MachineBtn:dialogCancel|@click=removeConfirm = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  // ── GcodePanel.vue ──
  "GcodePanel.vue|MachineBtn:abort|@click=emit('abort')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  "GcodePanel.vue|MachineBtn:close|@click=downloadError = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GcodePanel.vue|MachineBtn:close|@click=saveError = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GcodePanel.vue|MachineBtn:close|@click=uploadError = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GcodePanel.vue|MachineBtn:dialogCancel|@click=showDiscardConfirm = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GcodePanel.vue|MachineBtn:dialogCancel|@click=showRunDialog = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GcodePanel.vue|MachineBtn:dialogCancel|@click=uploadConflict = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GcodePanel.vue|MachineBtn:dialogDanger|@click=confirmDiscard":
    ["draft", "discards the program edit"],
  "GcodePanel.vue|MachineBtn:fileDiscard|@click=discardEdit":
    ["draft", "discards the local edit — never gated (package B: an edit must never be trapped)"],
  "GcodePanel.vue|MachineBtn:fileDownload|@click=downloadProgram":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "GcodePanel.vue|MachineBtn:inlineDanger|@click=discardEdit":
    ["draft", "discards the local edit — never gated (package B: an edit must never be trapped)"],
  "GcodePanel.vue|MachineBtn:inline|@click=emit('showStats')":
    ["nav", "opens the program statistics"],
  "GcodePanel.vue|MachineBtn:inline|@click=keepEditing":
    ["draft", "keeps the local edit (save conflict note)"],
  "GcodePanel.vue|MachineBtn:{resumeShown ? 'resume' : 'pause'}|@click=onPauseResume @keydown=pausePress.onKeydown @keyup=pausePress.onKeyup @pointerdown=pausePress.onPointerdown":
    ["stop", "Pause is a stop (no arm, BG-08); Resume is its own `resume` gate (armed) — the same button, the entry's gate per state"],
  "GcodePanel.vue|MachineInput:displaySettingNum|v-model.number=dialogSpindleSpeed":
    ["draft", "the run-from-line dialog's own fields: a draft; its confirm is under <Gate gate=\"run\">"],
  "GcodePanel.vue|MachineRadio:displaySetting|@update:modelValue=dialogSpindleDir = 'forward'":
    ["draft", "the run-from-line dialog's own fields: a draft; its confirm is under <Gate gate=\"run\">"],
  "GcodePanel.vue|MachineRadio:displaySetting|@update:modelValue=dialogSpindleDir = 'off'":
    ["draft", "the run-from-line dialog's own fields: a draft; its confirm is under <Gate gate=\"run\">"],
  "GcodePanel.vue|MachineRadio:displaySetting|@update:modelValue=dialogSpindleDir = 'reverse'":
    ["draft", "the run-from-line dialog's own fields: a draft; its confirm is under <Gate gate=\"run\">"],
  "GcodePanel.vue|MachineToggle:displaySetting|v-model=dialogSafeZ":
    ["draft", "the run-from-line dialog's own fields: a draft; its confirm is under <Gate gate=\"run\">"],
  "GcodePanel.vue|div|@click=item.kind === 'main' && onLineClick(item.lineNum)":
    ["local", "selects a program line (the selection; Run from line is `run`)"],
  "GcodePanel.vue|input|@change=onFileSelect":
    ["openerGated", "the hidden program file picker: opened only by Upload (sourceOp / sourceWrite); the gateway admits the upload for an armed connection"],
  "GcodePanel.vue|span|@click=interactive && onTokenClick($event, token) @mouseenter=interactive && onTokenMouseEnter($event, token) @mouseleave=interactive && onTokenMouseLeave()":
    ["nav", "a code word's reference tooltip"],
  // ── GcodeReferenceDialog.vue ──
  "GcodeReferenceDialog.vue|MachineInput:search|v-model=search":
    ["local", "filters, searches or plays the display"],
  "GcodeReferenceDialog.vue|MachineSelect:filter|v-model=filterGroup":
    ["local", "filters, searches or plays the display"],
  "GcodeReferenceDialog.vue|button|@click=toggleSort('code')":
    ["local", "sorts the reference table"],
  "GcodeReferenceDialog.vue|button|@click=toggleSort('name')":
    ["local", "sorts the reference table"],
  // ── HalshowTab.vue ──
  "HalshowTab.vue|MachineBtn:inline|@click=collapseAllHal":
    ["local", "HAL pin browser (Debug): expand, collapse, filter — reading"],
  "HalshowTab.vue|MachineBtn:inline|@click=expandAllHal":
    ["local", "HAL pin browser (Debug): expand, collapse, filter — reading"],
  "HalshowTab.vue|MachineBtn:inline|@click=toggleHalGroup(group)":
    ["local", "HAL pin browser (Debug): expand, collapse, filter — reading"],
  "HalshowTab.vue|MachineInput:search|v-model=halSearch":
    ["local", "HAL pin browser (Debug): expand, collapse, filter — reading"],
  // ── HelpIcon.vue ──
  "HelpIcon.vue|span|@click.prevent.stop=toggle @keydown=onKeydown @pointerdown=onPointerDown":
    ["nav", "opens a help popover"],
  // ── JogStrip.vue ──
  "JogStrip.vue|MachineBtn:{btn.axis < 0 ? 'jogStop' : 'jog'}|@click=onPadClick(btn) @contextmenu.prevent= @keydown=onJogKey(btn, $event) @pointercancel.prevent=stopJog(btn, $event) @pointerdown.prevent=startJog(btn, $event) @pointerleave.prevent=stopJog(btn, $event) @pointermove=slideOffCheck @pointerup.prevent=stopJog(btn, $event)":
    ["stop", "the jog pad: the centre Stop is a stop (jogStop, no arm) by pointer and by Enter / Space (R213 BG-29); every direction is `jog` (armed + homed), no keyboard jog"],
  "JogStrip.vue|MachineBtn:jogStop|@click=stopAllJog @contextmenu.prevent= @keydown=onStopKey":
    ["stop", "the Stop of the pages with the rotary axes or U V W, the pad's own twin (BG-08)"],
  "JogStrip.vue|MachineSelect:jogIncrement|@update:modelValue=(v: string | number | undefined) => { if (v != null) emit('update:jogIncrement', Number(v)) }":
    ["local", "a preselection for the NEXT jog (BG-05): no command; a running jog keeps its start values"],
  "JogStrip.vue|div|@focusin=onStepFocusin @focusout=onStepFocusout @keydown=onStepKeydown @pointerdown=holdStep":
    ["local", "the step block's own focus handling (the step itself is a free preselection)"],
  // ── KeyboardTab.vue ──
  "KeyboardTab.vue|td|@click=startCapture(action, $event)":
    ["gatedInHandler", "the key-capture cell: refuses while not armed and says why (startCapture → bindReason; the protected `keyboard` section)"],
  // ── MachineBtn.vue ──
  "MachineBtn.vue|span|@click=explain @keydown=gateExplain.onKeydown":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MachineChoice.vue ──
  "MachineChoice.vue|button|@click=activate":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MachineColor.vue ──
  "MachineColor.vue|input|@pointerdown=explain v-model=model :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MachineInput.vue ──
  "MachineInput.vue|input|@change=handOver @click=onTextClick @focus=onTextFocus @focusout=onTextFocusOut @input=onNativeInput @pointerdown=explain :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  "MachineInput.vue|input|@click=openKeypadFromInput @keydown.enter.prevent=openKeypadFromInput @keydown.space.prevent=openKeypadFromInput @pointerdown=onNumberPointerDown :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MachineRadio.vue ──
  "MachineRadio.vue|input|@pointerdown=explain v-model=model :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MachineSelect.vue ──
  "MachineSelect.vue|select|@keydown=begin @pointerdown=begin(); explain($event) v-model=choice :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MachineSlider.vue ──
  "MachineSlider.vue|input|@blur=onBlur @change=onNativeChange @contextmenu.prevent= @input=onInput @keydown=onKeyDown @lostpointercapture=onPointerEnd @pointercancel=onPointerEnd @pointerdown=onPointerDown @pointermove=onPointerMove @pointerup=onPointerEnd :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one; a touch drag starts only while its gate and every Gate around it are open (gestureBlocked)"],
  // ── MachineToggle.vue ──
  "MachineToggle.vue|input|@change=onChange :disabled=isDisabled":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  "MachineToggle.vue|span|@click=explain @keydown=explainKey":
    ["internal", "the catalog component's own element: disabled by its catalog gate (isDisabled), or the explanation affordance of a dimmed one"],
  // ── MacroBar.vue ──
  "MacroBar.vue|MachineBtn:abort|@click=fire({ cmd: 'abort' }, 'abort')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  // ── MacrosPanel.vue ──
  "MacrosPanel.vue|td|@click.stop=":
    ["local", "a row's control cell: stops the click from selecting the row — no action of its own; the controls in it carry their own gates (found since R213 BG-30)"],
  "MacrosPanel.vue|MachineToggle:deviceSetting|@update:modelValue=setOnBar(f.name, !!$event)":
    ["display", "a macro file on THIS device's bar: its own profile, free (OP3)"],
  "MacrosPanel.vue|MachineBtn:listActionDevice|@click=moveOnBar(f.name, -1)":
    ["display", "the bar order on THIS device: its own profile, free (OP3)"],
  "MacrosPanel.vue|MachineBtn:listActionDevice|@click=moveOnBar(f.name, 1)":
    ["display", "the bar order on THIS device: its own profile, free (OP3)"],
  "MacrosPanel.vue|MachineBtn:abort|@click=fire({ cmd: 'abort' }, 'abort')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  "MacrosPanel.vue|MachineBtn:close|@click=note = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "MacrosPanel.vue|MachineBtn:dialogCancel|@click=closeEditor":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "MacrosPanel.vue|MachineBtn:dialogCancel|@click=deleteAsk = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "MacrosPanel.vue|MachineBtn:dialogCancel|@click=discardAsk = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "MacrosPanel.vue|MachineBtn:dialogCancel|@click=replaceAsk = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "MacrosPanel.vue|MachineBtn:dialogDanger|@click=confirmDiscard":
    ["draft", "discards the macro editor's draft"],
  "MacrosPanel.vue|MachineBtn:fileDownload|@click=downloadSelected":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "MacrosPanel.vue|MachineBtn:inline|@click=keepEditing":
    ["draft", "keeps the macro draft (conflict note)"],
  "MacrosPanel.vue|MachineBtn:inline|@click=reload":
    ["read", "re-reads the macro file (conflict note)"],
  "MacrosPanel.vue|MachineBtn:retry|@click=reloadMacroFiles":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "MacrosPanel.vue|MachineInput:macroEdit|v-model=descModel":
    ["draft", "a field of the macro editor's draft; Save is sourceWrite"],
  "MacrosPanel.vue|MachineInput:macroEdit|v-model=nameModel":
    ["draft", "a field of the macro editor's draft; Save is sourceWrite"],
  "MacrosPanel.vue|MachineInput:macroEdit|v-model=titleModel":
    ["draft", "a field of the macro editor's draft; Save is sourceWrite"],
  "MacrosPanel.vue|MachineInput:macroSearch|v-model=searchText":
    ["local", "filters, searches or plays the display"],
  "MacrosPanel.vue|MachineSelect:macroSearch|v-model=barFilter":
    ["local", "filters, searches or plays the display"],
  "MacrosPanel.vue|button|@click=sortAsc = !sortAsc":
    ["local", "sorts the macro table"],
  "MacrosPanel.vue|tr|@click=selectedName = f.name":
    ["local", "selects a macro row (Run is probe + hold, editing sourceWrite)"],
  // ── MessagesDialog.vue ──
  "MessagesDialog.vue|MachineBtn:inline|@click=copyShown":
    ["local", "copies the shown messages to the clipboard"],
  "MessagesDialog.vue|MachineBtn:inline|@click=emit('clearAll')":
    ["local", "asks to clear this tab's message protocol"],
  "MessagesDialog.vue|MachineBtn:listAction|@click=emit('copy', messageLine(m, time(m.ts)))":
    ["local", "copies one message"],
  "MessagesDialog.vue|MachineBtn:listAction|@click=emit('dismiss', m.id)":
    ["local", "dismisses one message (this tab)"],
  "MessagesDialog.vue|MachineInput:search|v-model=search":
    ["local", "filters, searches or plays the display"],
  "MessagesDialog.vue|MachineSelect:filter|v-model=filter":
    ["local", "filters, searches or plays the display"],
  "MessagesDialog.vue|button|@click=toggleSort('source')":
    ["local", "sorts the message table"],
  "MessagesDialog.vue|button|@click=toggleSort('time')":
    ["local", "sorts the message table"],
  "MessagesDialog.vue|button|@click=toggleSort('type')":
    ["local", "sorts the message table"],
  // ── MoreMenu.vue ──
  "MoreMenu.vue|div|@click.capture=onClick @focusout=onFocusOut @keydown=onKeydown":
    ["nav", "the menu's own frame: an item's click closes the menu (capture phase), the arrows move between items, focus leaving closes it — the items carry their own gates (found since R213 BG-30)"],
  "MoreMenu.vue|MachineBtn:more|":
    ["nav", "opens the More menu; its items keep their own gates"],
  // ── NumberKeypadStrip.vue ──
  "NumberKeypadStrip.vue|MachineBtn:numClose|@click=hide @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numClr|@click=clear @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numDel|@click=del @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numDiscard|@click=cancel @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numEq|@click=evalExpr @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('.') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('0') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('1') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('2') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('3') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('4') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('5') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('6') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('7') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('8') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=append('9') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numKey|@click=confirm @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "the helper's confirm: carries its OWNER field's gate (canConfirm / the owner's gated enter — e.g. the MDI line's send is `ready`)"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=append('(') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=append(')') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=append('*') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=append('+') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=append('-') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=append('/') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "NumberKeypadStrip.vue|MachineBtn:numOp|@click=negate @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  // ── OffsetPanel.vue ──
  "OffsetPanel.vue|td|@click=startEditCell(row.name as string, axis, Number(row[axis]), $event)":
    ["gatedInHandler", "opens the offset keypad only under `probe` (startEditCell re-checks); locked, the value is text"],
  "OffsetPanel.vue|tr|@click=pinned = row.name as string":
    ["local", "selects the row for Clear (Clear itself is probe + hold)"],
  // ── ProbePanel.vue ──
  "ProbePanel.vue|MachineBtn:abort|@click=emit('abort')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  "ProbePanel.vue|MachineBtn:dialogCancel|@click=resetAsk = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "GridPicture.vue|g|@lostpointercapture=end($event, false) @pointercancel=end($event, false) @pointerdown=down($event, k.g) @pointermove=move @pointerup=end($event, true)":
    ["gatedInHandler", "a handle is drawn and dragged only under the scan fields' own gate (armed)"],
  "GridPicture.vue|rect|@lostpointercapture=end($event, false) @pointercancel=end($event, false) @pointerdown=down($event, GRID_BODY) @pointermove=move @pointerup=end($event, true)":
    ["gatedInHandler", "the frame is moved only under the scan fields' own gate (armed)"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=step = 'zero'":
    ["nav", "opens a step of the guided surface map"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=keepZero":
    ["nav", "opens a step of the guided surface map"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=step = 'grid'":
    ["nav", "opens a step of the guided surface map"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=step = 'scan'":
    ["nav", "opens a step of the guided surface map"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=step = 'cut'":
    ["nav", "opens a step of the guided surface map"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=emit('openTab', 'mdi')":
    ["nav", "opens the MDI tab — G92.1 is entered there"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=emit('openTab', 'program')":
    ["nav", "opens the Program tab"],
  "SurfaceGuide.vue|MachineBtn:guideNext|@click=emit('openTab', 'tools')":
    ["nav", "opens the Tools tab — the tool is loaded there"],
  "SurfaceGuide.vue|MachineBtn:retry|@click=emit('retryPoints')":
    ["read", "reads the recorded points again"],
  "SurfaceGuide.vue|MachineBtn:retry|@click=emit('retryGrid')":
    ["read", "reads the compensation grid again"],
  "ProbePanel.vue|MachineBtn:surfaceRefresh|@click=refreshSurface":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "ProbePanel.vue|MachineToggle:viewerSetting|@update:modelValue=emit('toggleSurfaceLayer', $event!)":
    ["display", "shows the surface map in the viewer: the free `viewer` section"],
  // ── SafetyStrip.vue ──
  "SafetyInfo.vue|MachineBtn:activeCodes|@click=emit('openActiveCodes')":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "SafetyStrip.vue|MachineBtn:arm|@click=emit('arm', !armed)":
    ["recovery", "Arm / Disarm: the authorization itself"],
  "SafetyStrip.vue|MachineBtn:estop|@click=onEstopClick @keydown=estopKeys.onKeydown @keyup=estopKeys.onKeyup @pointerdown=onEstopPointerDown":
    ["recovery", "E-Stop (always; acts on the PRESS and owns it — the same press never becomes a Reset, plan P1a) / E-Stop Reset on the release (disabled unless canResetEstop: armed; the gateway also refuses it while a trip is unacknowledged — one recovery map for both is package D, BG-11)"],
  "SafetyStrip.vue|MachineBtn:machineOn|@click=onPowerClick @keydown=powerPress.onKeydown @keyup=powerPress.onKeyup @pointerdown=powerPress.onPointerdown":
    ["dynamicGate", "Power: its Gate is `safety` while the shown status is current, `armed` while it is old — then Power off only (status truth S3); closed without arm either way"],
  "SafetyStrip.vue|div|@click.capture=onLockedClick @keydown.capture=onLockedKeydown @pointerdown.capture=onLockedPointerDown":
    ["stop", "around the E-Stop key while its Reset is locked: sends the E-Stop where the newest status no longer says E-Stop, never a reset (Codex R802 MT-I286)"],
  // ── ScrubBar.vue ──
  "ScrubBar.vue|MachineBtn:scrub|@click=togglePlay":
    ["local", "the program scrub: display only; simulation mode's entry needs the machine off and closes every machine gate (simMode.ts)"],
  "ScrubBar.vue|MachineBtn:scrub|@click=backToStart":
    ["local", "the program scrub: display only; simulation mode's entry needs the machine off and closes every machine gate (simMode.ts)"],
  "ScrubBar.vue|MachineSlider:scrubPos|@input=onScrubInput v-model=sPos":
    ["local", "the program scrub: display only; simulation mode's entry needs the machine off and closes every machine gate (simMode.ts)"],
  "ScrubBar.vue|MachineToggle:simToggle|v-model=simToggleModel":
    ["local", "the program scrub: display only; simulation mode's entry needs the machine off and closes every machine gate (simMode.ts)"],
  "ScrubBar.vue|MachineSelect:simSpeed|v-model=speedChoice":
    ["local", "the program scrub: display only; simulation mode's entry needs the machine off and closes every machine gate (simMode.ts)"],
  "ScrubBar.vue|MachineBtn:scrub|@click=emit('open-sim-tab')":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  // ── DevicesSettings.vue ──
  "DevicesSettings.vue|MachineBtn:retry|@click=loadDevices":
    ["read", "reads the device list again after a failed read"],
  "DevicesSettings.vue|MachineInput:deviceSetting|v-model=newName":
    ["draft", "the name an UNSAVED device is saved under (M8): a field of this tab until Save device"],
  "DevicesSettings.vue|MachineBtn:deviceOwnAction|@click=saveDevice":
    ["display", "Save device (M8): this browser's UNSAVED device gets its own profile — free, like its rename (the gateway admits only the connection's own unsaved device)"],
  "DevicesSettings.vue|MachineToggle:deviceSetting|@update:modelValue=saveSim v-model=simOn":
    ["display", "this device's simulation switch: its own profile, free; it acts once the gateway holds it (greyed until the device is saved, M8)"],
  "DevicesSettings.vue|MachineBtn:listActionDevice|@click=ask = { kind: 'rename', d: null, name: deviceInfo.name }":
    ["nav", "opens the ask for this device's rename; the confirm decides"],
  "DevicesSettings.vue|MachineBtn:listActionDevice|@click=ask = { kind: 'reset', d: null }":
    ["nav", "opens the ask for this device's reset; the confirm decides"],
  "DevicesSettings.vue|MachineInput:{askOwn ? 'deviceSetting' : 'deviceSettingOther'}|v-model=ask.name":
    ["draft", "the rename ask's name field: this device's own free, another device's armed (deviceSettingOther); the confirm decides"],
  "DevicesSettings.vue|MachineBtn:dialogCancel|@click=ask = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "DevicesSettings.vue|MachineBtn:{ask.kind === 'rename' ? 'dialogConfirm' : 'dialogDanger'}|@click=confirmAsk":
    ["dynamicGate", "the ask's confirm under <Gate :gate=\"askOwn ? 'always' : 'armed'\">: this device's own rename and reset are free, another device's change needs arm"],
  // ── SettingsPanel.vue ──
  "SettingsPanel.vue|MachineBtn:dialogCancel|@click=resetTarget = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "SettingsPanel.vue|MachineBtn:dialogDanger|@click=confirmReset":
    ["dynamicGate", "the reset's confirm under <Gate :gate=\"isProtectedSection(resetTarget) ? 'armed' : 'always'\">: a protected section needs arm, a display section none (Q2)"],
  "SettingsPanel.vue|MachineBtn:inline|@click=onPaletteModeChange('auto')":
    ["display", "the viewer palette back to automatic: the free `viewer` section"],
  "SettingsPanel.vue|MachineBtn:listAction|@click=resetMachineColor(part.id)":
    ["display", "a machine part's colour back to the default: the free `viewer` section"],
  "SettingsPanel.vue|MachineBtn:resetDisplay|@click=resetTarget = 'display'":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineBtn:resetDisplay|@click=resetTarget = 'viewer'":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineColor:cameraSetting|@update:modelValue=saveCamTracked v-model=camOverlayColor":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineColor:viewerSetting|@update:modelValue=onColorChange(row.role as UserRole, $event!)":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineColor:viewerSetting|@update:modelValue=onMachineColorChange(part.id, $event!)":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineInput:cameraSetting|@change=saveCamTracked v-model.number=camCircleRadius":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineInput:cameraSetting|@change=saveCamTracked v-model.number=camGridSpacing":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:displaySetting|@update:modelValue=setTheme('auto') v-model=themeMode":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:displaySetting|@update:modelValue=setTheme('dark') v-model=themeMode":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:displaySetting|@update:modelValue=setTheme('hc-dark') v-model=themeMode":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:displaySetting|@update:modelValue=setTheme('hc-light') v-model=themeMode":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:displaySetting|@update:modelValue=setTheme('light') v-model=themeMode":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=hud.scale = s.value; save()":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onPaletteModeChange('auto')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onPaletteModeChange('custom')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onPreviewModeChange('part')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onPreviewModeChange('programmed')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onProjectionChange('parallel')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onProjectionChange('perspective')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onTrackModeChange('none')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onTrackModeChange('tool')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineRadio:viewerSetting|@update:modelValue=onTrackModeChange('wcs')":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineSlider:cameraSetting|@update:modelValue=saveCamTracked v-model=camOverlayOpacity":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:cameraSetting|@update:modelValue=saveCamTracked v-model=camShowCircle":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:cameraSetting|@update:modelValue=saveCamTracked v-model=camShowCrosshair":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:cameraSetting|@update:modelValue=saveCamTracked v-model=camShowGrid":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:displaySetting|@update:modelValue=saveKeepAwake v-model=keepAwake":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:displaySetting|@update:modelValue=saveStartFullscreen v-model=startFullscreen":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:viewerSetting|@update:modelValue=hud[t.key] = $event!; save()":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:viewerSetting|@update:modelValue=onLayerChange(HUD_LAYER, $event!)":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:viewerSetting|@update:modelValue=onLayerChange(lf.key, $event!)":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:viewerSetting|@update:modelValue=onLayerOnTopChange(lf.key as OnTopLayer, $event!)":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  "SettingsPanel.vue|MachineToggle:viewerSetting|@update:modelValue=setMachineEdges(machineEdgesOn); save() v-model=machineEdgesOn":
    ["display", "a display setting (display / viewer / panels / camera): free (Q2)"],
  // ── SimPanel.vue ──
  "SimPanel.vue|MachineBtn:scrub|@click=simStep(KINDS[filter], -1)":
    ["local", "the Sim tab: the simulation's filter, its steps and its list — display (simulation mode closes every machine gate)"],
  "SimPanel.vue|MachineBtn:scrub|@click=simStep(KINDS[filter], 1)":
    ["local", "the Sim tab: the simulation's filter, its steps and its list — display (simulation mode closes every machine gate)"],
  "SimPanel.vue|MachineSelect:filter|v-model=filter":
    ["local", "the Sim tab: the simulation's filter, its steps and its list — display (simulation mode closes every machine gate)"],
  "SimPanel.vue|span|@keydown=onPickKey($event, r)":
    ["local", "the Sim tab: the simulation's filter, its steps and its list — display (simulation mode closes every machine gate)"],
  "SimPanel.vue|tr|@click=show(r, $event)":
    ["local", "the Sim tab: the simulation's filter, its steps and its list — display (simulation mode closes every machine gate)"],
  // ── SpindleStrip.vue ──
  "SpindleStrip.vue|MachineBtn:spindleStop|@click=emit('spindleStop')":
    ["stop", "a stop: open without arm (BG-08 / BG-18); the backend's state decides"],
  "SpindleStrip.vue|MachineInput:stripInput|@input=emit('update:rpmInput', +($event.target as HTMLInputElement).value)":
    ["local", "the RPM preselection for the next Fwd / Rev (BG-05); Fwd / Rev / ± are `ready`"],
  // ── TabNav.vue ──
  "TabNav.vue|MachineBtn:{variant === 'main' ? 'tabMain' : 'tabSub'}|@click=emit('update:modelValue', t.id)":
    ["nav", "tab navigation"],
  // ── TabPanel.vue ──
  "TabPanel.vue|MachineSelect:tabSelect|@update:model-value=onSelect":
    ["nav", "tab navigation"],
  // ── TextKeypadStrip.vue ──
  "TextKeypadStrip.vue|MachineBtn:numClose|@click=closeTextSessionByOperator('closed by the operator') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numKey|@click=insert(k) @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numKey|@click=target?.enter() @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "the helper's confirm: carries its OWNER field's gate (canConfirm / the owner's gated enter — e.g. the MDI line's send is `ready`)"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=inputSession.shift = !inputSession.shift @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=insert(' ') @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=setPage(p) @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.backspace() @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.clear?.() @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.moveCursor?.(-1) @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.moveCursor?.(1) @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.redo?.() @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.tab?.() @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  "TextKeypadStrip.vue|MachineBtn:numOp|@click=target?.undo?.() @contextmenu.prevent= @pointerdown.prevent=":
    ["local", "an input-helper key: edits the owner field's draft only"],
  // ── ThreeViewer.vue ──
  "ThreeViewer.vue|MachineBtn:viewPreset|@click=resetBackplot":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ThreeViewer.vue|MachineBtn:viewPreset|@click=setView('reset')":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ThreeViewer.vue|MachineBtn:viewerQuickToggle|@click=togglePip":
    ["display", "shows / hides the camera picture-in-picture in THIS tab, stored in the free `camera` section for the next page load"],
  "ThreeViewer.vue|MachineBtn:viewerTrackMode|@click=emit('track-mode', TRACK_NEXT[trackMode])":
    ["display", "what the 3D camera follows: this device's own viewer setting"],
  "ThreeViewer.vue|MachineBtn:windowToggle|@click=notesOpen = !notesOpen":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ThreeViewer.vue|MachineBtn:windowToggle|@click=toolDetailsOpen = !toolDetailsOpen":
    ["display", "shows / hides the loaded tool's details under the HUD's tool line in THIS tab — not stored (plan speeds S3)"],
  // ── HudToolDetails.vue ──
  "HudToolDetails.vue|MachineBtn:retry|@click=emit('retry')":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  // ── ToolLoadDialog.vue ──
  "ToolLoadDialog.vue|MachineBtn:dialogCancel|@click=emit('close')":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolLoadDialog.vue|MachineBtn:retry|@click=checkAgain":
    ["read", "compares the tool table file with LinuxCNC's again: a read, sends nothing"],
  // ── ToolTablePanel.vue ──
  "ToolTablePanel.vue|MachineBtn:close|@click=endLoadResult":
    ["nav", "dismisses a note"],
  "ToolTablePanel.vue|MachineBtn:close|@click=loadError = null":
    ["nav", "dismisses a note"],
  "ToolTablePanel.vue|MachineBtn:fileBrowse|@click=openLoad(readLoadBtn)":
    ["read", "compares the tool table file with LinuxCNC's and opens the dialog: a read, sends nothing"],
  "ToolTablePanel.vue|MachineBtn:fileBrowse|@click=openLoad(writeLoadBtn)":
    ["read", "compares the tool table file with LinuxCNC's and opens the dialog: a read, sends nothing"],
  "ToolTablePanel.vue|MachineBtn:close|@click=downloadError = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:close|@click=importError = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:close|@click=importResult = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:close|@click=written = null":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:dialogCancel|@click=cancelDelete":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:dialogCancel|@click=cancelImport":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:dialogCancel|@click=closeEditModal":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:dialogCancel|@click=replaceConfirm = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:dialogCancel|@click=showEditDiscard = false":
    ["nav", "closes, cancels, navigates or switches a view — no effect beyond the screen"],
  "ToolTablePanel.vue|MachineBtn:dialogDanger|@click=confirmEditDiscard":
    ["draft", "discards the tool editor's draft"],
  "ToolTablePanel.vue|MachineBtn:fileBrowse|@click=previewImportFile(importFile)":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "ToolTablePanel.vue|MachineBtn:retry|@click=fetchTools":
    ["read", "reads: a download, a retry of a read, a library preview or opening the file browser (BG-02, BG-14)"],
  "ToolTablePanel.vue|MachineInput:toolSearch|v-model=searchText":
    ["local", "filters, searches or plays the display"],
  "ToolTablePanel.vue|MachineSelect:toolSearch|v-model=filterType":
    ["local", "filters, searches or plays the display"],
  "ToolTablePanel.vue|button|@click=toggleSort('D')":
    ["local", "sorts the tool table"],
  "ToolTablePanel.vue|button|@click=toggleSort('T')":
    ["local", "sorts the tool table"],
  "ToolTablePanel.vue|button|@click=toggleSort('Z')":
    ["local", "sorts the tool table"],
  "ToolTablePanel.vue|input|@change=onImportFileSelect":
    ["openerGated", "the hidden tool-library picker: opened by Upload (fileBrowse) — a preview, a read; applying is toolTableWrite"],
  "ToolTablePanel.vue|tr|@click=onToolTap(tool, $event)":
    ["local", "a tool row's hover preview on touch"],
  // ── ViewCube.vue ──
  "ToolsetterSettings.vue|MachineBtn:g30Discard|@click=discardG30":
    ["draft", "discards the G30 draft back to the stored values — nothing written; it waits for a sent save (P4-6)"],
  "ViewCube.vue|canvas|@click=onClick @pointerleave=onPointerLeave @pointermove=onPointerMove":
    ["nav", "the orientation cube: the viewer's camera"],
};

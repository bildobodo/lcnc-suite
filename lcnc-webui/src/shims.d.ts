declare module 'troika-three-text' {
  import { Object3D } from 'three';
  export class Text extends Object3D {
    text: string;
    fontSize: number;
    color: number | string;
    anchorX: string | number;
    anchorY: string | number;
    font: string | null;
    outlineWidth: number | string;
    outlineColor: number | string;
    outlineBlur: number | string;
    depthWrite: boolean;
    sync(callback?: () => void): void;
    dispose(): void;
  }
}

// Diagnostic hook on window for the 3D viewer — exposed so dev-tools can
// inspect the last build state without ad-hoc `(window as any)` casts.
// Top-level `interface Window` in a script-mode .d.ts augments the global
// Window without making this file a module (which would break the troika
// ambient declaration above).
/** A pin in the 3D view (viewer diag). */
interface PinDiag { visible: boolean; top: number[]; screen: { x: number; y: number } | null; onTop: boolean; row: number; renderOrder: number | null; labelScreen: { x: number; y: number } | null }
/** One request's contact tables as the viewer holds them (round B2). */
interface ContactsDiag {
  id: number; generation: number; shards: number; pairs: number; deltas: number;
  rows: { episodes: number; intervals: number; gaps: number } | null;
  held: { generation: number; rows: { episodes: number; intervals: number; gaps: number } | null } | null;
}
interface ViewerDiag {
  getDraftPlane?: () => { visible: boolean; label: string | null; position: number[]; world: number[];
    normal: number[]; edge: string | null; children: number } | null;
  ready: boolean;
  meshCount?: number;
  boundsValid?: boolean;
  timestamp?: number;
  error?: string;
  // Viewer palette (design wave D8c): resolved roles, the colours actually on
  // the tagged materials, and the stored mode — e2e/viewer.spec.ts reads it.
  getPalette?: () => { resolved: Record<string, string>; drawn: Record<string, string>; mode: string };
  tintPart?: (id: string, on: boolean) => void;
  setCollisionHits?: (hits: { line: number; frac?: number; rapid?: boolean; possible?: boolean; near?: number; atStart?: boolean; ordinal?: number }[]) => boolean;
  setCollisionNote?: (note: string | null) => boolean;
  setCollisionStartDependent?: (sd: { fromLine: number; toLine: number; whole: boolean; untracked?: boolean; unbound?: boolean } | null) => boolean;
  setCollisionShards?: (n: number | null) => void;
  /** The measurement's lifted runaway backstop (checks-through, decisions deviation 15): diag only, memory only. */
  setCollisionMaxSamples?: (n: number | null) => void;
  getCollisionMaxSamples?: () => number | null;
  /** Every main check carries the witness, idle ones too (plan checks v3 §3). */
  setCollisionWitness?: (on: boolean) => void;
  /** Issue a witness tick now on the ONE counter (driver ticks, plan checks v3 §3.1). */
  collisionTick?: () => { tick: number; at: number };
  /** What the phase evaluator binds (e2e/phaseProof.ts), page clock. */
  getWitnessLog?: () => {
    ticks: Array<{ tick: number; at: number }>;
    words: Array<{ request: number; shard: number | null; gen: number | null; instance: string; tick: number; recv: number; progress?: number }>;
    ends: Array<{ request: number; shard: number | null; gen: number | null; instance: string; tick: number; recv: number }>;
    models: Array<{ request: number; shard: number | null; instance: string; built: boolean; recv: number }>;
    results: Array<{ request: number; recv: number }>;
  };
  clearWitnessLog?: () => void;
  /** The collision start admission (plan checks v3 §2): open or not, the
   *  catch-up owed, the refusals by start path, the logical job owned. */
  getStartGate?: () => { admitted: boolean; owed: boolean; continueOwed: boolean; refused: Record<string, number>; job: number };
  /** The published main view's questions, each kind's worst time in ms (Codex R158's measurement). */
  timeContactQueries?: () => { targets: number; ms: Record<string, number> } | null;
  getContacts?: () => {
    main: ContactsDiag | null; side: ContactsDiag | null; dropped: number; messages: number; acks: number; maxDeltaRows: number;
    /** The shown side results and their tables (Codex R147 VP-I106), every request held. */
    entry: { id: number; tables: ContactsDiag | null } | null;
    runSide: { id: number; tables: ContactsDiag | null } | null;
    ids: number[];
    stats: { requests: number; rows: { episodes: number; intervals: number; gaps: number }; allocated: number; used: number };
  };
  /** The bodies the clash tint lights now. */
  getClashTint?: () => string[];
  getScrubPose?: () => { joints: (number | null)[]; tlo: number[] | null; tool: number | null; cum: number | null; line: number | null } | null;
  /** A request's contact rows by name: the shown result's, or the request in flight's. */
  getContactRows?: (which?: "result" | "main") => Array<{ pair: string[]; flags: number; onset: number; end: number; closeAt: number;
    closeDist: number; ivs: number[][] }> | null;
  /** Hold the main sweep — the test seam's hold (why "diag"), the only one
   *  there is: kept through a stop, park and continue, the pool and its fall
   *  back; released only by setSweepHold(false). */
  setSweepHold?: (on: boolean) => void;
  /** The simulation's work on this device (settings split package 2): a
   *  collision worker alive, a check busy, a result, a run check, a check
   *  scheduled — all false with the simulation off. */
  getSimulationWork?: () => { worker: boolean; busy: boolean; result: boolean; run: boolean; scheduled: boolean };
  getCollisionSummary?: () => { shards: number; hits: number; pairCount: number; pairsPrescreened: number; staticContacts: number; truncated: unknown; sweepMs: number; samples: number; onsets: number[]; uncertified: string | null } | null;
  /** The basis the last main sweep was built from (plan „Prüfung im Lauf“ 1c). */
  getCollisionBasis?: () => { kind: "idle" | "run"; runId: number | null; g5x: number[]; g92: number[];
    rotationXy: number; toolOffset: number[]; toolNum: number | null; toolDiam: number | null;
    toolLen: number | null } | null;
  getCollisionPrevious?: () => { collisions: number; complete: boolean; version: number | null } | null;
  getRunCheckLog?: () => string[];
  getShownVersion?: () => number | null;
  getHeaderText?: () => { state: string; proven: { programId: string; version: number } | null;
                          shownCheck: { id: string | null; version: number | null; source: string | null } | null };
  getCollisionRequestMeta?: () => { maxShards: number | null; sliceMs: number | null; range: number | null; copies?: number; transferred?: number; detached?: number } | null;
  getCollisionStopped?: () => { covered: number; reason: "motion" } | null;
  getCollisionHoldLog?: () => string[];
  /** P2b-2: the idle check's decision wait — open or not, since when (page clock). */
  getDriftWait?: () => { waiting: boolean; why: string | null; since: number | null; gen: [number, number] | null; round: number | null; now: number };
  /** Main checks started; one running, one parked, a result on hand (E1). */
  getCollisionActivity?: () => { starts: number; busy: boolean; resumable: boolean; result: boolean; progress: number };
  getCollisionRange?: () => { fromCum: number; fromLine: number; empty?: true; boundary: number } | null;
  /** Every troika label, how many laid out, and every 3D label as drawn (viewer/labelPlate.ts): its text colour, outline width, plate colour and alpha. */
  getLabels?: () => { total: number; laidOut: number; labels: { text: string; kind: string; color: string; outline: number | string; plate: string | null;
    alpha: number | null; plateShown: boolean; depthTest: boolean | null }[] };
  /** Every shown label's plate on the page (CSS px) from its mesh's vertices, the last PREPARED pose — `shown`: "drawn" exactly, "skipped" by a pose decision (on screen within half a px), "pending" (a frame to come, or a lost context); an axes label's triad origin and its tips' heights over it. */
  getLabelBoxes?: () => { shown: "drawn" | "skipped" | "pending"; boxes: { kind: string; text: string; x0: number; y0: number; x1: number; y1: number;
    origin: { x: number; y: number } | null; tips: number[] | null }[] };
  /** Hide / show every 3D label's plate (the text stays) — the pixel probe's ground. */
  setLabelPlatesShown?: (on: boolean) => void;
  // Viewer contrast plan (R1/R2): each role's drawn material kind (the form
  // cue), width and opacity; the longest visible segment of a role on screen.
  getRoleMaterials?: () => { role: string; kind: string; widthPx: number | null; dashed: boolean; opacity: number; transparent: boolean }[];
  // Part B (Codex R39 VP39-01): the path memory ledger by owner.
  getGroundGridDepth?: () => { min: number; max: number; near: number; far: number } | null;
  getPathBox?: () => { min: number[]; max: number[] } | null;
  setCameraPose?: (position: number[], target: number[]) => void;
  getPathMemory?: () => { mode: string; cpu: Record<string, number>; gpu: Record<string, number>; allocated: number; peak: number;
    generation: number; pairs: { source: number; lod: number; drawn: number } };
  // VP188-02 E2 (plan basiswechsel-last 3a/3b): the drawn path's key, the
  // wanted one, the hold; a seam that keeps part-frame replies out
  getPathBasis?: () => { drawn: string | null; want: string | null; behind: boolean; stale: boolean;
    hold: "free" | "parsing" | "after_parse" | "loading"; held: boolean;
    /** A collision re-check noted while holding (E1). */
    checkHeld: boolean; mode: "part" | "programmed" | null;
    /** The display the preview mode asks for — a fallback never changes it. */
    wantMode: "part" | "programmed" | null;
    /** Why a parse in the status holds nothing now — null: admitted. */
    admission: string | null };
  holdPartFrameReplies?: (on: boolean) => void;
  setBakeDebounceMs?: (ms: number) => void;
  failNextPartFrameReply?: () => void;
  /** How many part-frame replies are queued, without releasing them (a spec's signal). */
  heldPartFrameReplies?: () => number;
  /** How often the re-bake and the re-check debounce timers fired (a spec's signal). */
  getDebounceFired?: () => { bake: number; check: number; settle: number };
  /** Whether a re-check timer is set — a spec's proof that a change scheduled none. */
  checkTimerPending?: () => boolean;
  releasePartFrameReplies?: () => number;
  projectRole?: (role: string) => { x: number; y: number; dx: number; dy: number; length: number } | null;
  projectRoleSegments?: (role: string) => { x: number; y: number; dx: number; dy: number; length: number }[];
  // Viewer contrast plan (V4): the tilted work plane as drawn, and a seam to
  // draw a simulated plane (null = none, undefined = back to live).
  getToolTip?: () => number[] | null;
  getBackplot?: () => { points: number; segments: number };
  /** A pin: shown, its point, on screen, on top; its label's row (stacked over a covered pin) and fixed draw order (operator 2026-12-06). */
  getToolsetter?: () => PinDiag | null;
  getToolChange?: () => PinDiag | null;
  /** The control-point pin (operator 2026-10-01): world = the machine frame. */
  getControlPoint?: () => (Partial<PinDiag> & { visible: boolean; world: number[]; label: string | null }) | null;
  /** The bounds' geometry-anchored pattern (package 4, boxLines.patternDiag). */
  getBoundsPattern?: (role: "bounds" | "toolpathBounds" | "reachRoom" | "reachPart") =>
    { cells: number[]; segments: { unit: number; a: number[]; b: number[]; ta: number; tb: number }[] } | null;
  /** Zoom about the orbit target (> 1 closer). */
  zoomBy?: (factor: number) => void;
  /** Record what each rendered frame DREW (end-mark lengths, CSS-px object scale factors). */
  startFrameProbe?: () => void;
  takeFrameProbe?: () => { bars: number[]; scales: { name: string; factor: number }[] }[];
  /** Test seam: a segment soup (machine frame) as the Machine Reach outline. */
  setReachSoup?: (room: number[]) => void;
  /** The toolpath box's dimension end marks (package 4), world, 6 floats each. */
  getBoxTicks?: () => number[][] | null;
  /** The bounds' type labels (package 4, label variant (ii)). */
  getBoxTypeLabels?: () => { machine: { visible: boolean; onTop: boolean; text: string; screen: { x: number; y: number } } | null;
    program: { visible: boolean; onTop: boolean; text: string; screen: { x: number; y: number } } | null; count: number };
  /** Test seam: hide / show the type labels (the variant (i) render). */
  setBoxTypeLabelsShown?: (on: boolean) => void;
  /** The viewer canvas on the page (CSS px). */
  canvasRect?: () => { left: number; top: number; right: number; bottom: number } | null;
  /** World points on the page in CSS px; null behind the camera. */
  projectPoints?: (points: number[][]) => ({ x: number; y: number; inside: boolean } | null)[];
  getPlane?: () => { visible: boolean; label: string | null; role: string | null; dashed: boolean;
    edge: { color: string; opacity: number; transparent: boolean } | null; arrowStale: boolean; hudWord: string | null } | null;
  simulatePlane?: (plane: number[] | null | undefined) => void;
  getAppearance?: () => {
    grid: { visible: boolean; position: number[]; color: number[] } | null;
    outlinedParts: number;
    parts: { id: string; normalsVersion: number; position: number[]; color: string }[];
  };
  // Camera gate (WP5): the default frame must start outside every non-stock
  // part for every orbit direction — e2e/viewer.spec.ts drives these.
  getCamera?: () => { position: number[]; target: number[]; near: number; far: number;
    ortho: boolean; minDistance: number } | null;
  getPartBounds?: () => { id: string; min: number[]; max: number[] }[];
  getFrameBox?: () => { min: number[]; max: number[] } | null;
  setView?: (preset: string) => void;
  getViewCube?: () => { canvas: number[]; faces: { label: string; opacity: number; border: number[][];
    arrows: { axis: string; start: number[]; tip: number[]; letter: number[]; letterHalf: number }[] }[] } | null;
  /** F16: the viewer's draws since load (any cause), the pose decisions
   *  (skipped / drawn by reason), the ViewCube's own draws and what the
   *  decisions cost (count, summed and largest ms; the bound's share alone). */
  getDrawStats?: () => { draws: number; poseSkip: number; staleLabels: number; poseDraw: Record<string, number>; cubeDraws: number;
    decideN: number; decideMsSum: number; decideMsMax: number; boundMsSum: number; boundMsMax: number };
  /** F16 oracle: the largest screen distance (px) of a real vertex between its drawn and its current matrix. */
  getPoseLag?: () => number | null;
  /** F16 oracle: keep its own snapshot of every draw (off: none; null lag). */
  watchPoseLag?: (on: boolean) => void;
  /** F16: whether any drawable under the object named `name` was in the last frame (null: no such object). */
  drewObject?: (name: string) => boolean | null;
  setViewDirection?: (dir: number[], distance?: number) => void;
  switchProjection?: () => void;
  defaultFrameDir?: number[];
  // Snapshot of THREE.WebGLRenderer.info — set when the renderer exists.
  // Returns null when there is no renderer yet (pre-init or after teardown).
  getRenderInfo?: () => {
    geometries: number;
    textures: number;
    programs: number;
    calls: number;
    triangles: number;
  } | null;
}

// Leak probe (frontend split, A2): live THREE.WebGLRenderer.info counts plus
// our own backplot/toolpath instance tallies, available whenever the renderer
// exists (unlike __viewerDiag.getRenderInfo, which is gated on a successful
// build). e2e/viewer.spec.ts polls this across reconnect/reload cycles to
// assert resource counts return to a stable baseline — a monotonic climb is a
// disposal leak (the "~1 hr in" stutter class).
interface ViewerLeakProbe {
  geometries: number;   // renderer.info.memory.geometries
  textures: number;     // renderer.info.memory.textures
  programs: number;     // renderer.info.programs.length (unique shaders)
}


interface Window {
  __viewerDiag?: ViewerDiag;
  __viewerLeakProbe?: () => ViewerLeakProbe | null;
}

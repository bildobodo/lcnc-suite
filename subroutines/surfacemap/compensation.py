#!/usr/bin/env python3
# Origin: https://github.com/scottalford75/LinuxCNC-3D-Printing
# Fork:   https://github.com/bildobodo/surfacemap_usertab
"""Copyright (C) 2020 Scott Alford, scottalford75@gmail.com

This program is free software; you can redistribute it and/or modify
it under the terms of the GNU 2 General Public License as published by
the Free Software Foundation; either version 2 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; if not, write to the Free Software
Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA
"""

update = 0.05	# this is how often the z external offset value is updated based on current x & y position 

import sys
import signal
import io, os.path, time, json, tempfile, zlib
import numpy as np
from scipy.interpolate import griddata
from enum import Enum, unique

import linuxcnc

# Cooperative shutdown: halrun sends SIGTERM on unload. time.sleep() in the
# main loop is interrupted by the signal in the main thread, so the loop
# exits within one tick (~50 ms) instead of waiting for halrun's SIGKILL.
# Registered at module top so it works even if Compensation.__init__ raises
# during argv validation below.
_running = True
def _stop(*_):
	global _running
	_running = False
signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)

@unique
class States(Enum):
    START = 1
    IDLE = 2
    LOADMAP = 3
    RUNNING = 4
    RESET = 5
    STOP = 6


class Compensation :
	def __init__(self) :
		self.comp = {}
		if len(sys.argv)<2:
			print ("ERROR! No input file name specified!")
			sys.exit()

		self.filename = sys.argv[1]

		# Map CLI method name to U32 index (for HAL pin default).
		# Validate strictly — a typo in HAL config (e.g. "cubuc") used to silently
		# fall back to cubic, masking the misconfiguration.
		_VALID_METHODS = {"nearest": 0, "linear": 1, "cubic": 2}
		if len(sys.argv) < 3:
			print("ERROR! No interpolation method specified (expected one of: nearest, linear, cubic)", file=sys.stderr)
			sys.exit(2)
		_method_arg = sys.argv[2]
		if _method_arg not in _VALID_METHODS:
			print(f"ERROR! Unknown interpolation method '{_method_arg}'. Expected one of: {sorted(_VALID_METHODS)}", file=sys.stderr)
			sys.exit(2)
		self.default_method = _VALID_METHODS[_method_arg]
		# LCNC Suite: only a map fixed at the machine (MACHINE_HEAD) is applied,
		# and only the one an ON names (request). A file without that head, read
		# over the work position, and an ON that names nothing are as before
		# with the word "legacy" here, and only then.
		if sys.argv[3:] not in ([], ["legacy"]):
			print(f"ERROR! Unknown argument {sys.argv[3:]} (only: legacy)", file=sys.stderr)
			sys.exit(2)
		self.legacy = sys.argv[3:] == ["legacy"]
		self.machine = False	# the loaded map is one fixed at the machine
		self.mapId = None	# the file the points are from
		self.gridOf = None	# what the grid was made of: file, resolution, method
		self.fixedKins = None	# the INI's kinematics never switch; None: not read
		self.saidNoIni = False

	# The first line of a map the gateway made from a complete scan: its X/Y are
	# MACHINE coordinates of the tip, so no zero, G92, G52 or rotation - from
	# the panel, a program or MDI - moves it. Its Z is the height over the Z
	# zero, and follows that zero.
	MACHINE_HEAD = "# map 1 machine"

	# HAL U32 → scipy griddata method name
	METHOD_NAMES = {0: "nearest", 1: "linear", 2: "cubic"}

	class NotTheMap(ValueError):
		"""The file is not the one the ON names."""

	def loadMap(self, keep=False, want=None) :
		"""The file's points and the grid of the method chosen. keep: only the
		grid anew - the points are the ones Z is moved by now, whatever file
		stands there meanwhile. want: the file must be this one (mapIdOf).
		Read ONCE: what it is, its head and its points are of one state."""
		method = self.METHOD_NAMES.get(int(self.h['method']), 'cubic')

		# data coordinates and values (np.loadtxt reads over the # lines)
		if not keep:
			with open(self.filename, "rb") as f:
				raw = f.read()
			mapId = self.mapIdOf(raw)
			if want is not None and mapId != want:
				raise self.NotTheMap(f"it is {mapId}, asked for {want}")
			text = raw.decode("utf-8", "replace")
			data = np.loadtxt(io.StringIO(text), dtype=float, delimiter=" ", usecols=(0, 1, 2), ndmin=2)
			if not np.isfinite(data).all():
				raise ValueError("a point is no number")
			self.mapId, self.machine, self.data = mapId, text.split("\n", 1)[0].rstrip() == self.MACHINE_HEAD, data
		gridOf = (self.mapId, self.h['resolution'], self.h['method'])
		if gridOf == self.gridOf:
			return
		self.gridOf = None
		self.x_data = self.data[:,0]
		self.y_data = self.data[:,1]
		self.z_data = self.data[:,2]

		# get the x and y, min and max values from the data
		self.xMin = float(np.min(self.x_data))
		self.xMax = float(np.max(self.x_data))
		self.yMin = float(np.min(self.y_data))
		self.yMax = float(np.max(self.y_data))

		print (" xMin = ", self.xMin)
		print (" xMax = ", self.xMax)
		print (" yMin = ", self.yMin)
		print (" yMax = ", self.yMax)
		print (" method = ", method)

		# higher resolution target grid to interpolate to
		self.xSteps = max(2, round((self.xMax-self.xMin) / self.h['resolution']) + 1)
		self.ySteps = max(2, round((self.yMax-self.yMin) / self.h['resolution']) + 1)
		self.x = np.linspace(self.xMin, self.xMax, self.xSteps)
		self.y = np.linspace(self.yMin, self.yMax, self.ySteps)
		self.xi,self.yi = np.meshgrid(self.x,self.y)

		# interpolate the higher res copy, zi has all the offset values but need to be transposed
		self.zi = griddata((self.x_data,self.y_data),self.z_data,(self.xi,self.yi),method=method)
		self.zi = np.transpose(self.zi)

		# Backfill out-of-hull NaN ONCE at the source: cubic/linear griddata yields
		# NaN outside the probe points' convex hull (e.g. the bbox corners of a
		# round part's scan). self.zi feeds BOTH runtime compensation and the UI
		# grid — a NaN reaching compensate() crashed this component mid-RUNNING
		# ("cannot convert float NaN to integer"), freezing the eoffset with
		# nothing left alive to disable. Off-hull cells take the nearest probe
		# point's value: the same hold-the-edge semantics the XY clamp already
		# applies off-map. (An earlier fix filled only the decimated viz copy —
		# wrong altitude; the runtime consumer stayed exposed.)
		zi_nan = np.isnan(self.zi)
		if zi_nan.any():
			near = np.transpose(griddata((self.x_data, self.y_data), self.z_data,
			                             (self.xi, self.yi), method='nearest'))
			self.zi = np.where(zi_nan, near, self.zi)
			print(f" backfilled {int(zi_nan.sum())} out-of-hull cells with nearest-probe values", flush=True)

		# Write interpolated grid for UI visualization (atomic: temp + rename).
		# Decimated to MAX_VIZ on the longer axis so the JSON stays ~tens of KB
		# for the /comp_grid HTTP fan-out. self.zi above remains full-resolution
		# for runtime HAL compensation — this decimation affects the browser
		# surface-mesh preview only, never the offset values applied at runtime.
		# self.zi is complete (backfilled above), so the slice needs no fill of
		# its own — the browser still receives a COMPLETE grid (a95fc7d).
		MAX_VIZ = 60
		nx, ny = len(self.x), len(self.y)
		xi_idx = np.linspace(0, nx - 1, min(nx, MAX_VIZ), dtype=int)
		yi_idx = np.linspace(0, ny - 1, min(ny, MAX_VIZ), dtype=int)
		viz_x = self.x[xi_idx]
		viz_y = self.y[yi_idx]
		viz_zi = self.zi[np.ix_(xi_idx, yi_idx)]

		grid_path = os.path.splitext(self.filename)[0] + "-grid.json"
		tmp_path = None		# bound only once mkstemp has made the file
		try:
			grid_dir = os.path.dirname(grid_path) or "."
			fd, tmp_path = tempfile.mkstemp(suffix=".json", dir=grid_dir)
			with os.fdopen(fd, "w") as f:
				json.dump({
					"x": viz_x.tolist(),
					"y": viz_y.tolist(),
					"zi": viz_zi.tolist(),
					"method": int(self.h['method']),
				}, f)
			os.rename(tmp_path, grid_path)
		except OSError as e:
			print(f" Grid write failed: {e}")
			try:
				if tmp_path is not None:
					os.unlink(tmp_path)
			except OSError as cleanup_err:
				print(f"  Warning: tmp cleanup failed for {tmp_path}: {cleanup_err}")
		self.gridOf = gridOf


	@staticmethod
	def mapIdOf(raw) :
		"""Which file this is: its bytes, as the gateway names it. Never 0."""
		return zlib.crc32(raw) or 1


	def request(self) :
		"""(enable-in, number, map, halted) of the last ON or OFF from the gateway,
		read in this order: an ON writes map, halted, number, enable, an OFF
		enable, number. Its numbers are odd for an ON, even for an OFF. No such
		pins (another hal_watchdog.py, none loaded): number 0, nothing asked."""
		enable = self.h["enable-in"]
		try:
			number = self.hal.get_value("webui-safety.compensation-number")
			return enable, number, self.hal.get_value("webui-safety.compensation-map"), bool(self.hal.get_value("webui-safety.compensation-halted"))
		except Exception as e:
			if not self.saidNoPins:
				self.saidNoPins = True
				print(f"[COMP] no number from the gateway: {type(e).__name__}: {e}", flush=True)
			return enable, 0, 0, False


	def threeAxis(self, s) :
		"""Is this a machine that can neither tilt nor turn the tool against the
		work? No rotary axis, and kinematics that do not switch (trivkins, or none
		declared). Not read counts as no. The map moves machine Z alone: anywhere
		else it is a wrong one (the gateway's rule too: status_runtime.can_tilt)."""
		if self.fixedKins is None:
			try:
				ini = linuxcnc.ini(s.ini_filename)
				self.fixedKins = ((ini.find("KINS", "KINEMATICS") or "").split() or ["trivkins"])[0] == "trivkins"
			except Exception as e:
				if not self.saidNoIni:
					self.saidNoIni = True
					print(f"[COMP] kinematics not read, nothing is switched on: {type(e).__name__}: {e}", flush=True)
		mask = s.axis_mask
		return self.fixedKins is True and mask > 0 and not mask & 0b111000


	def rise(self, s, halted) :
		"""enable-out up: True. Never beside a program, an MDI line or a macro: it
		may be measuring a tool, and Z would move on top of it. `halted`: this
		ON is for the program that stands at the question for it. `rising` is up
		around the look and the step: a program that starts in between finds it
		up, however long this process is held there (tool_touch_off.ngc)."""
		self.h["rising"] = 1
		try:
			s.poll()
			paused = bool(s.paused) or s.interp_state == linuxcnc.INTERP_PAUSED
			if not (paused if halted else s.interp_state == linuxcnc.INTERP_IDLE and not paused):
				return False
			self.h["enable-out"] = 1
			self.h["on-count"] = (self.h["on-count"] + 1) % 2**32
			return True
		finally:
			self.h["rising"] = 0


	def answer(self, req, mapId=0) :
		"""The ON or OFF number req is dealt with: mapId moves Z now, 0: none
		does. The number is away while the map is written, so whoever finds the
		same number before and after it read the map of that number."""
		self.h["on-done"] = 0
		self.h["map-on"] = mapId
		self.h["on-done"] = req


	def tryLoadMap(self, keep=False, want=None) :
		"""The file loaded: True. A file that cannot be is said and ends nothing -
		an exception here used to end the component."""
		try:
			self.loadMap(keep, want)
			return True
		except Exception as e:
			print(f"[COMP] map not loaded: {type(e).__name__}: {e}", flush=True)
			return False


	def position(self, s) :
		"""The tip's X/Y in the map's own coordinates."""
		if self.machine:
			return (s.actual_position[0] - s.tool_offset[0], s.actual_position[1] - s.tool_offset[1])
		return (self.h['x-pos'], self.h['y-pos'])


	def compensate(self, s) :
		self.xpos, self.ypos = self.position(s)

		#Get the nearest point in the high resolution array (off the map: its edge)
		self.Xn = np.argmin(np.abs(self.x - self.xpos))
		self.Yn = np.argmin(np.abs(self.y - self.ypos))
		
		# get the nearest compensation offset and convert to counts (s32) with a scale (float) 
		# Requested offset == counts * scale
		self.scale = 0.001

		zo = self.zi[self.Xn,self.Yn]
		compensation = float(zo / self.scale)
		
		return compensation


	def correct(self, s) :
		"""Z's correction for where the machine stands now. The scale before the
		counts: motion moves by a CHANGE of the counts times the scale it finds
		beside it, once."""
		fadeHeight = self.h["fade-height"]
		zPos = self.h["z-pos"]

		if fadeHeight == 0 :
			compScale = 1
		elif zPos < fadeHeight :
			compScale = (fadeHeight - zPos)/fadeHeight
			if compScale > 1 :
				compScale = 1
		else :
			compScale = 0

		if s.task_state == linuxcnc.STATE_ON :
			# get the compensation if machine power is on, else set to 0
			# otherwise we loose compensation eoffset if machine power is cycled
			# when compensation is enable
			compensation = self.compensate(s)
			self.h["scale"] = self.scale
			self.h["counts"] = compensation * compScale
		else :
			self.h["counts"] = 0


	def run(self) :
		import hal
		
		self.hal, self.saidNoPins = hal, False
		self.h = hal.component("compensation")
		self.h.newpin("enable-in", hal.HAL_BIT, hal.HAL_IN)
		self.h.newpin("enable-out", hal.HAL_BIT, hal.HAL_OUT)
		self.h.newpin("scale", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("counts", hal.HAL_S32, hal.HAL_OUT)
		self.h.newpin("clear", hal.HAL_BIT, hal.HAL_OUT)
		self.h.newpin("x-pos", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("y-pos", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("z-pos", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("fade-height", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("resolution", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("eoffset", hal.HAL_FLOAT, hal.HAL_IN)
		self.h.newpin("eoffset-limited", hal.HAL_BIT, hal.HAL_IN)
		self.h.newpin("method", hal.HAL_U32, hal.HAL_IN)
		self.h.newpin("reload-req", hal.HAL_U32, hal.HAL_IN)
		self.h.newpin("grid-version", hal.HAL_U32, hal.HAL_OUT)
		# LCNC Suite: an ON names the map it is for (request). on-done: the last ON
		# or OFF dealt with; map-on: the file that moves Z, 0: none (answer).
		self.h.newpin("on-done", hal.HAL_U32, hal.HAL_OUT)
		self.h.newpin("map-on", hal.HAL_U32, hal.HAL_OUT)
		# how often enable-out rose, counted right AFTER it and before it can
		# fall: who reads this, then finds it off, and later finds it off and
		# then reads the same, knows that Z was moved by nothing in between -
		# whatever time passes between two reads (surface_scan.ngc)
		self.h.newpin("on-count", hal.HAL_U32, hal.HAL_OUT)
		self.h.newpin("rising", hal.HAL_BIT, hal.HAL_OUT)	# see rise()
		# a map may be made and used here (threeAxis); surface_scan.ngc asks it
		self.h.newpin("three-axis", hal.HAL_BIT, hal.HAL_OUT)
		self.h.ready()
		print(" grid-version pin created (U32 OUT)", flush=True)

		s = linuxcnc.stat()

		currentState = States.START
		prevState = States.STOP
		# set again in the START state, which always runs first (currentState above)
		prevMethod = None
		prevReloadReq = None
		PrevResolution = None
		refused = False	# this ON found no map to use, or a program running: it is over, whatever comes later
		drained = 0.0001	# set anew in the START state

		self.h['resolution'] = 1 # 1 mm, in machine units from the START state on
		self.h['method'] = self.default_method

		try:
			while _running:
				time.sleep(update)
				
				# get linuxcnc task_state status for machine on / off transitions
				s.poll()
				self.h["three-axis"] = self.threeAxis(s)
				enableIn, req, want, halted = self.request()
				# not dealt with yet: an ON is, once its enable is there too (it is
				# written last), an OFF once the enable fell
				new = req not in (0, self.h["on-done"])
				asked = new and req % 2 == 1
				if new and req % 2 == 0 and not enableIn:
					self.answer(req, int(self.h["map-on"]))
				if asked or not enableIn:
					refused = False
				
				if currentState == States.START :
					if currentState != prevState :
						print("\nCompensation entering START state")
						prevState = currentState
						
					# do start-up tasks
					if os.path.isfile(self.filename):
						print(" %s last modified: %s" % (self.filename, time.ctime(os.path.getmtime(self.filename))))
					else:
						print(" %s not found -- waiting for probe data" % self.filename)
					
					prevMethod = self.h['method']
					prevReloadReq = self.h['reload-req']
					PrevResolution = None

					self.h["counts"] = 0
					# 1 mm on an inch machine too (linear_units: units per mm)
					self.h["resolution"] = s.linear_units or 1
					# what counts as drained: 0.0001 mm, on an inch machine too
					drained = 0.0001 * (s.linear_units or 1)

					# transition to IDLE state
					currentState = States.IDLE
				
				elif currentState == States.IDLE :
					if currentState != prevState :
						print("\nCompensation entering IDLE state")
						prevState = currentState
						self.h["clear"] = 0	# a drain that was over at once left it set
						
					# Recompute grid preview when method changes OR gateway requests
					# a reload (set after surface_scan.ngc completes — file is then
					# guaranteed closed/atomic). No mtime polling: writes are
					# incremental during scans, polling would race with partial files.
					currentMethod = self.h["method"]
					currentReloadReq = self.h["reload-req"]
					if os.path.isfile(self.filename) and (
						currentMethod != prevMethod or currentReloadReq != prevReloadReq
					):
						if self.tryLoadMap():
							self.h["grid-version"] = (self.h["grid-version"] + 1) % 2**32
							reason = "reload requested" if currentReloadReq != prevReloadReq else "method changed"
							print("	Grid recomputed for preview (%s while idle), grid-version=%d" % (reason, self.h["grid-version"]), flush=True)
						prevMethod = currentMethod
						prevReloadReq = currentReloadReq

					# stay in IDLE state until compensation is enabled
					if enableIn and not refused :
						currentState = States.LOADMAP
			
				elif currentState == States.LOADMAP :
					applied = prevState == States.RUNNING	# another method while on
					if currentState != prevState :
						print("\nCompensation entering LOADMAP state")
						prevState = currentState

					# No map to use (none there, not readable, not fixed at the
					# machine): this enable is over - a map made later must never
					# move Z by itself. From a drain that was interrupted (RESET) the
					# offset still goes to 0.
					noMap = States.RESET if self.h["enable-out"] else States.IDLE
					if not enableIn:
						currentState = noMap
						continue
					why, gridWas = None, self.gridOf
					currentMethod = self.h['method']
					if not self.h["three-axis"]:
						why = "a rotary axis or kinematics that switch: 3-axis machines only"
					elif not (applied or asked or self.legacy):
						why = "this ON names no map"
					elif not applied and not os.path.isfile(self.filename):
						why = "no map file"
					elif not self.tryLoadMap(keep=applied, want=want if asked and not applied else None):
						why = "the map cannot be used"
					elif not (self.machine or self.legacy):
						why = "the map is not fixed at the machine (no complete scan made it)"
					if why:
						self.h["counts"] = 0
						print("[COMP] %s - not switched on" % why, flush=True)
						self.answer(req)
						refused, currentState = True, noMap
						continue
					if self.gridOf != gridWas:
						self.h["grid-version"] = (self.h["grid-version"] + 1) % 2**32
						print("	Compensation map loaded, grid-version=%d" % self.h["grid-version"], flush=True)
					PrevResolution = self.h['resolution']
					prevMethod = currentMethod
					# Up FIRST, then the first correction, then the answer: whoever
					# reads "answered, with a map" finds the enable up and Z on its
					# way - there is no ON answered and still to come, and a Z that
					# stands after the answer stands at its value (comp_proof.py).
					# Asked here, behind the load: that may have taken seconds
					if not self.h["enable-out"] and not self.rise(s, halted):
						print("[COMP] a program is running - not switched on", flush=True)
						self.answer(req)
						refused, currentState = True, States.IDLE
						continue
					if not applied:
						# a drain this ON interrupted left it set: under it no
						# correction moves Z
						self.h["clear"] = 0
						self.correct(s)
						self.answer(req, self.mapId or 0)

					# transition to RUNNING state
					currentState = States.RUNNING
				
				elif currentState == States.RUNNING :
					if currentState != prevState :
						print("\nCompensation entering RUNNING state")
						prevState = currentState
			
					if enableIn and not asked :
						# reload map if method or resolution changed at runtime
						if self.h['method'] != prevMethod or self.h['resolution'] != PrevResolution:
							currentState = States.LOADMAP
							continue

						self.correct(s)

					else :
						# transition to RESET state (another ON: it brings its own map)
						currentState = States.RESET
						
				elif currentState == States.RESET :
					if currentState != prevState :
						print("\nCompensation entering RESET state")
						prevState = currentState
						# Zero counts and pulse clear WHILE STILL ENABLED
						# (disabling first would freeze the offset — counts are delta-based)
						self.h["counts"] = 0
						self.h["clear"] = 1
					elif self.h["clear"] :
						# Release clear after one iteration
						self.h["clear"] = 0

					# Wait for eoffset to drain to ~0 before disabling
					# (eoffset ramps via OFFSET_AV_RATIO, can't disable until it reaches 0)
					if abs(self.h["eoffset"]) < drained :
						self.h["enable-out"] = 0
						self.h["map-on"] = 0
						currentState = States.IDLE
					elif enableIn and not refused :
						# User re-enabled during drain — go back to running
						currentState = States.LOADMAP

		except KeyboardInterrupt:
			raise SystemExit
		finally:
			# Fail-safe: never exit leaving a frozen eoffset behind. A fatal error
			# used to kill the component with counts/enable-out still asserted —
			# the offset froze at its last value and "disable" had nothing left to
			# talk to. Best-effort compressed RESET sequence (zero counts + clear
			# pulse while still enabled, per the delta-counts rule above, then
			# drop enable) so downstream HAL sees compensation cleanly off.
			try:
				self.h["counts"] = 0
				self.h["clear"] = 1
				time.sleep(0.05)  # a few servo cycles so the clear pulse latches
				self.h["clear"] = 0
				self.h["enable-out"] = 0
				self.h["map-on"] = 0
				print("[COMP] failsafe teardown: counts zeroed, clear pulsed, enable dropped", flush=True)
			except Exception as e:
				print(f"[COMP] failsafe teardown failed: {e}", flush=True)
			try:
				self.h.exit()
			except Exception as e:
				print(f"[COMP] h.exit failed: {e}", flush=True)

comp = Compensation()
comp.run()

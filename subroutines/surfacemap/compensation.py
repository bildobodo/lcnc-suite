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
import os.path, time, json, tempfile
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
		# LCNC Suite: only a map fixed at the machine (MACHINE_HEAD) is applied.
		# A file without that head is read over the work position as before
		# with the word "legacy" here, and only then.
		if sys.argv[3:] not in ([], ["legacy"]):
			print(f"ERROR! Unknown argument {sys.argv[3:]} (only: legacy)", file=sys.stderr)
			sys.exit(2)
		self.legacy = sys.argv[3:] == ["legacy"]
		self.machine = False	# the loaded map is one fixed at the machine

	# The first line of a map the gateway made from a complete scan: its X/Y are
	# MACHINE coordinates of the tip, so no zero, G92, G52 or rotation - from
	# the panel, a program or MDI - moves it. Its Z is the height over the Z
	# zero, and follows that zero.
	MACHINE_HEAD = "# map 1 machine"

	# HAL U32 → scipy griddata method name
	METHOD_NAMES = {0: "nearest", 1: "linear", 2: "cubic"}

	def loadMap(self, keep=False) :
		"""The file's points and the grid of the method chosen. keep: only the
		grid anew - the points are the ones Z is moved by now, whatever file
		stands there meanwhile."""
		method = self.METHOD_NAMES.get(int(self.h['method']), 'cubic')

		# data coordinates and values (np.loadtxt reads over the # lines)
		if not keep:
			with open(self.filename) as f:
				machine = f.readline().rstrip() == self.MACHINE_HEAD
			data = np.loadtxt(self.filename, dtype=float, delimiter=" ", usecols=(0, 1, 2), ndmin=2)
			if not np.isfinite(data).all():
				raise ValueError("a point is no number")
			self.machine, self.data = machine, data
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


	def tryLoadMap(self, keep=False) :
		"""The file loaded: True. A file that cannot be is said and ends nothing -
		an exception here used to end the component."""
		try:
			self.loadMap(keep)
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


	def run(self) :
		import hal
		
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
		self.h.ready()
		print(" grid-version pin created (U32 OUT)", flush=True)

		s = linuxcnc.stat()

		currentState = States.START
		prevState = States.STOP
		# set again in the START state, which always runs first (currentState above)
		prevMapTime = 0
		prevMethod = None
		prevReloadReq = None
		PrevResolution = None
		refused = False	# this enable found no map to use: it is over, whatever file comes later

		self.h['resolution'] = 1 # 1 mm, in machine units from the START state on
		self.h['method'] = self.default_method

		try:
			while _running:
				time.sleep(update)
				
				# get linuxcnc task_state status for machine on / off transitions
				s.poll()
				if not self.h["enable-in"]:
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
					
					prevMapTime = 0
					prevMethod = self.h['method']
					prevReloadReq = self.h['reload-req']
					PrevResolution = None  # read at LOADMAP line 243 before assignment at 248

					self.h["counts"] = 0
					# 1 mm on an inch machine too (linear_units: units per mm)
					self.h["resolution"] = s.linear_units or 1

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
					if self.h["enable-in"] and not refused :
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
					if not self.h["enable-in"]:
						currentState = noMap
						continue
					if not applied and not os.path.isfile(self.filename):
						print("[COMP] no map file - not switched on", flush=True)
						refused, currentState = True, noMap
						continue

					mapTime = prevMapTime if applied else os.path.getmtime(self.filename)
					currentMethod = self.h['method']

					#if mapTime != prevMapTime:
					if (mapTime != prevMapTime) or (self.h['resolution'] != PrevResolution) or (currentMethod != prevMethod):
						if not self.tryLoadMap(keep=applied):
							prevMapTime = 0
							self.h["counts"] = 0
							refused, currentState = True, noMap
							continue
						self.h["grid-version"] = (self.h["grid-version"] + 1) % 2**32
						print("	Compensation map loaded, grid-version=%d" % self.h["grid-version"], flush=True)
						prevMapTime = mapTime
						PrevResolution = self.h['resolution']
						prevMethod = currentMethod

					if not (self.machine or self.legacy):
						self.h["counts"] = 0
						print("[COMP] the map is not fixed at the machine (no complete scan made it) - not switched on", flush=True)
						refused, currentState = True, noMap
						continue

					# transition to RUNNING state
					currentState = States.RUNNING
				
				elif currentState == States.RUNNING :
					if currentState != prevState :
						print("\nCompensation entering RUNNING state")
						prevState = currentState
			
					if self.h["enable-in"] :
						# reload map if method or resolution changed at runtime
						if self.h['method'] != prevMethod or self.h['resolution'] != PrevResolution:
							currentState = States.LOADMAP
							continue

						self.h["enable-out"] = 1
						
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
							self.h["counts"] = compensation * compScale
							self.h["scale"] = self.scale
						else :
							self.h["counts"] = 0
						
					else :
						# transition to RESET state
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
					if abs(self.h["eoffset"]) < 0.0001 :
						self.h["enable-out"] = 0
						currentState = States.IDLE
					elif self.h["enable-in"] and not refused :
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
				print("[COMP] failsafe teardown: counts zeroed, clear pulsed, enable dropped", flush=True)
			except Exception as e:
				print(f"[COMP] failsafe teardown failed: {e}", flush=True)
			try:
				self.h.exit()
			except Exception as e:
				print(f"[COMP] h.exit failed: {e}", flush=True)

comp = Compensation()
comp.run()

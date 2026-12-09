// Pure projection counterexamples for the R631 PLAN, not product failures.
// Usage: node this-file.mjs /absolute/path/to/three/build/three.module.js
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
const THREE = await import(pathToFileURL(process.argv[2]).href);
const H = 1080, W = 1920;
const v = (x, y, z) => new THREE.Vector3(x, y, z);
const perspective = new THREE.PerspectiveCamera(45, W / H, 0.1, 1000);
const ortho = new THREE.OrthographicCamera(-10 * W / H, 10 * W / H, 10, -10, 0.1, 1000);
for (const camera of [perspective, ortho]) {
  camera.updateProjectionMatrix();
  camera.updateMatrixWorld(true);
}
const rows = [];
function displacement(name, camera, from, to, estimatedPx, inputs) {
  const a = from.clone().project(camera), b = to.clone().project(camera);
  for (const p of [a, b]) assert.ok(Math.abs(p.x) < 1 && Math.abs(p.y) < 1 && Math.abs(p.z) < 1);
  const actualPx = Math.hypot((b.x - a.x) * W / 2, (b.y - a.y) * H / 2);
  assert.ok(estimatedPx < 0.5 && actualPx > 0.5);
  rows.push({name, inputs, estimatedPx, actualPx, from: from.toArray(), to: to.toArray(), bothInsideFrustum: true});
}
// Off-axis scene: Euclidean distance minus sphere radius is NOT minimum view depth.
const center = v(7, 0, -10), radius = 1;
const depth = Math.max(perspective.near, center.length() - radius);
const proposedWpp = 2 * depth * Math.tan(Math.PI / 8) / H;
displacement('perspective_off_axis_depth', perspective, center,
  center.clone().add(v(0, 0.49 * proposedWpp, 0)), 0.49,
  {sceneCenter: center.toArray(), radius, proposedDepth: depth, proposedWpp});
// Even fixing depth alone does not bound projection under a combined X/Z move.
const correctedDepth = 9.9;
const correctedWpp = 2 * correctedDepth * Math.tan(Math.PI / 8) / H;
const direction = v(1, 0, 0.7).normalize();
displacement('perspective_projection_derivative', perspective, center,
  center.clone().addScaledVector(direction, 0.49 * correctedWpp), 0.49,
  {sceneCenter: center.toArray(), radius: 0.1, correctedDepth, correctedWpp, direction: direction.toArray()});
// Small body far from its pivot: body sphere radius is not the rotary lever arm.
const wpp = 20 / H, bodyRadius = 1, theta = 0.49 * wpp / bodyRadius;
const p = v(10, 0, -10);
displacement('rotary_lever_arm', ortho, p,
  p.clone().applyAxisAngle(v(0, 0, 1), theta), 0.49,
  {bodySphereCenter: p.toArray(), bodyRadius, rotationAxis: 'Z through origin', thetaRadians: theta, wpp});
// applyState supports multiple translations on one group, including parallel DOFs.
displacement('two_accumulated_linear_dofs', ortho, v(0, 0, -10),
  v(2 * 0.3 * wpp, 0, -10), 0.3,
  {eachJointEstimatedPx: 0.3, joints: 2, direction: 'X for both', wpp});
console.log(JSON.stringify({review:'R631', subject:'plan at 416eb157; product base eee16342',
  threeRevision: THREE.REVISION, buffer: [W, H], tests: rows.length,
  result:'All four proposed skip cases exceed 0.5 px in direct projection', cases: rows}, null, 2));

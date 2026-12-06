import {describe,it,expect} from 'vitest';
import {labelRows,LABEL_ROW_PX,POINT_MARKER} from './pointMarker';
const b=(y:number)=>({x:100,y,w:180});
function distances(ys:number[],held=new Set<string>()) {
 const r=labelRows(ys.map(b),held);
 const final=ys.map((y,i)=>y-r.rows[i]!*LABEL_ROW_PX);
 return {rows:r.rows, final, stacked:r.stacked};
}
describe('R594: screen separation after actual placement',()=>{
 it('control: coincident labels separated',()=>{
  expect(distances([100,100,100]).final).toEqual([100,84,68]);
 });
 for(const dy of [9,15])it(`later label ${dy}px below: remains readable`,()=>{
  const r=distances([100,100+dy]);
  console.log(JSON.stringify({dy,...r}));
  expect(Math.abs(r.final[0]!-r.final[1]!)).toBeGreaterThanOrEqual(POINT_MARKER.labelPx);
 });
 it('held row remains readable after drifting 19px down',()=>{
  const r=distances([100,119],new Set(['0:1']));
  console.log(JSON.stringify(r));
  expect(Math.abs(r.final[0]!-r.final[1]!)).toBeGreaterThanOrEqual(POINT_MARKER.labelPx);
 });
 it('a moved label must not land on the third label',()=>{
  const r=distances([100,100,83]);
  console.log(JSON.stringify(r));
  expect(Math.abs(r.final[1]!-r.final[2]!)).toBeGreaterThanOrEqual(POINT_MARKER.labelPx);
 });
});

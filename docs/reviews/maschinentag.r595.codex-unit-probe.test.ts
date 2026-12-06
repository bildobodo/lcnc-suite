import {describe,it,expect} from 'vitest';
import {labelRows,LABEL_ROW_PX,POINT_MARKER} from './pointMarker';
const b=(y:number)=>({x:100,y,w:180});
function distances(ys:number[],prev:number[]=[]) {
 const rows=labelRows(ys.map(b),prev);
 const final=ys.map((y,i)=>y-rows[i]!*LABEL_ROW_PX);
 return {rows, final};
}
describe('R595: screen separation after actual placement',()=>{
 it('control: coincident labels separated',()=>{
  expect(distances([100,100,100]).final).toEqual([100,84,68]);
 });
 for(const dy of [9,15])it(`later label ${dy}px below: remains readable`,()=>{
  const r=distances([100,100+dy]);
  console.log(JSON.stringify({dy,...r}));
  expect(Math.abs(r.final[0]!-r.final[1]!)).toBeGreaterThanOrEqual(POINT_MARKER.labelPx);
 });
 it('held row remains readable after drifting 19px down',()=>{
  const r=distances([100,119],[0,1]);
  console.log(JSON.stringify(r));
  expect(Math.abs(r.final[0]!-r.final[1]!)).toBeGreaterThanOrEqual(POINT_MARKER.labelPx);
 });
 it('a moved label must not land on the third label',()=>{
  const r=distances([100,100,83]);
  console.log(JSON.stringify(r));
  expect(Math.abs(r.final[1]!-r.final[2]!)).toBeGreaterThanOrEqual(POINT_MARKER.labelPx);
 });
});

// Every step uses the preceding placement, including reversals and pairs
// entering/leaving horizontal overlap. This checks the resulting geometry,
// not the preferred row number.
it('R595: all pairs stay clear through deterministic moving histories',()=>{
 let prev:number[]=[]; let samples=0; let minGap=Infinity;
 for(const direction of [1,-1]) for(let k=0;k<1200;k++) {
  const t=direction*k/19;
  const boxes=[{x:0,y:0,w:110},{x:50*Math.sin(t/9),y:55*Math.sin(t/3),w:80},{x:160*Math.cos(t/7),y:65*Math.sin(t/5),w:190}];
  const rows=labelRows(boxes,prev);
  for(let i=0;i<3;i++) for(let j=i+1;j<3;j++) {
   const a=boxes[i]!,b=boxes[j]!;
   if(Math.abs(a.x-b.x)<(a.w+b.w)/2+4) {
    const gap=Math.abs((a.y-16*rows[i]!)-(b.y-16*rows[j]!));
    minGap=Math.min(minGap,gap); samples++;
    expect(gap,JSON.stringify({k,direction,boxes,prev,rows})).toBeGreaterThanOrEqual(14-1e-9);
   }
  }
  expect(rows.every(v=>Number.isInteger(v)&&v>=0&&v<=10)).toBe(true);
  prev=rows;
 }
 console.log('R595_HISTORY '+JSON.stringify({steps:2400,pairs:samples,minGap}));
});

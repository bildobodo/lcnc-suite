import { describe, expect, it, vi } from 'vitest';
import { meshClosure } from './insideCheck';
import { referenceMeshClosure } from './meshClosureReference.fixture';

function rand(seed:number) { return () => { seed=(Math.imul(seed,1664525)+1013904223)|0;return (seed>>>0)/4294967296; }; }
function soup(seed:number) {
 const r=rand(seed), vertices:number[][]=[];
 for(let i=0;i<3+Math.floor(r()*100);i++)vertices.push(Array.from({length:3},()=>{
   const v=Math.floor(r()*20)-10;return r()<.3?v*.00049:v;
 }));
 const out:number[]=[];
 for(let i=0;i<2+Math.floor(r()*180);i++){
   const t=Array.from({length:3},()=>vertices[Math.floor(r()*vertices.length)]!);
   out.push(...t.flat());
   if(r()<.15)out.push(...t.flat());
   if(r()<.15)out.push(...[t[2]!,t[1]!,t[0]!].flat());
 }
 return new Float32Array(out);
}
const tri=new Float32Array([0,0,0,1,0,0,0,1,0]);
function concat(...xs:Float32Array[]) {const out=new Float32Array(xs.reduce((n,x)=>n+x.length,0));let i=0;for(const x of xs){out.set(x,i);i+=x.length;}return out;}
describe('mesh closure preserves the previous directed-edge census',()=>{
 it('a reverse cancels an unmatched edge; duplicates count once per direction',()=>{
   const reverse=new Float32Array([0,1,0,1,0,0,0,0,0]);
   expect(meshClosure(tri)).toMatchObject({open:3,repeated:0,closed:false});
   expect(meshClosure(concat(tri,reverse))).toMatchObject({open:0,repeated:0,closed:true});
   expect(meshClosure(concat(tri,tri,tri,reverse))).toMatchObject({open:0,repeated:3,closed:false});
   expect(meshClosure(concat(tri,tri,reverse,reverse))).toMatchObject({open:0,repeated:6,closed:false});
 });
 it('same representatives, components, open and repeated counts on 2000 seeded soups',()=>{
   for(let seed=1;seed<=2000;seed++)expect(meshClosure(soup(seed)),`seed ${seed}`).toEqual(referenceMeshClosure(soup(seed)));
 });
 it('empty, collapsed, nonfinite and signed-zero inputs retain their exact contract',()=>{
   for(const input of [new Float32Array(),new Float32Array(27),concat(tri,tri.slice(0,4)),new Float32Array([-0,0,0,0,-0,0,NaN,Infinity,-Infinity])])
     expect(meshClosure(input)).toEqual(referenceMeshClosure(input));
 });
 it('the string-key path retains the same counts when a numeric pair key cannot be exact',()=>{
   for(let seed=1;seed<=40;seed++){
     const p=soup(seed),expected=referenceMeshClosure(p);
     const safe=vi.spyOn(Number,'isSafeInteger').mockReturnValue(false);
     let actual;try{actual=meshClosure(p);expect(safe).toHaveBeenCalled();}finally{safe.mockRestore();}
     expect(actual).toEqual(expected);
   }
 });
});

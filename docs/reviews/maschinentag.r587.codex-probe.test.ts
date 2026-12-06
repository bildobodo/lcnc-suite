import {it,expect} from 'vitest';
import {pageCheck} from './startCheck';
it('R587: a failed current preview is explicitly not checked',()=>{
  const r=pageCheck({simulationOn:true,activeId:'p.1',shownProgramId:'p.1',shownVersion:1,
    originProgramId:'p.1',originVersion:1,previewWords:null,refresh:null,failed:'cap',
    decoding:false,basisPending:false,sweep:null});
  expect(r.calc).toBe('not_checked');
  expect(r.result).toBeNull();
  expect(r.lines[0]?.text).toBe('Preview stopped — cap');
});

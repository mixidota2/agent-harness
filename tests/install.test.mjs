import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {planInstall,applyPlan} from '../scripts/install.mjs';

test('dry-run is read-only; selected skills exclude unrelated components',()=>{
  const home=fs.mkdtempSync(path.join(os.tmpdir(),'harness-install-'));
  const plan=planInstall(home,{skills:true,only:'design-python-code'});
  assert.equal(plan.length,2);
  assert.deepEqual(fs.readdirSync(home),[]);
  assert.ok(plan.every(p=>p.source.endsWith('design-python-code')));
});
test('existing files are never overwritten; no partial application',()=>{
  const home=fs.mkdtempSync(path.join(os.tmpdir(),'harness-install-'));
  const dest=path.join(home,'.codex/skills/design-python-code');
  fs.mkdirSync(path.dirname(dest),{recursive:true});fs.writeFileSync(dest,'user content');
  assert.throws(()=>planInstall(home,{skills:true,only:'design-python-code'}),/conflicts/);
  assert.equal(fs.readFileSync(dest,'utf8'),'user content');
  assert.equal(fs.existsSync(path.join(home,'.pi')),false);
});
test('apply rechecks destinations changed after planning',()=>{
  const home=fs.mkdtempSync(path.join(os.tmpdir(),'harness-install-'));
  const plan=planInstall(home,{skills:true,only:'design-python-code'});
  fs.mkdirSync(path.dirname(plan[1].destination),{recursive:true});
  fs.writeFileSync(plan[1].destination,'new user content');
  assert.throws(()=>applyPlan(plan),/changed/);
  assert.equal(fs.existsSync(plan[0].destination),false);
});
test('unknown skills and relative home are rejected',()=>{
  assert.throws(()=>planInstall('relative',{skills:true}),/absolute/);
  assert.throws(()=>planInstall(os.tmpdir(),{skills:true,only:'../bad'}),/Unknown/);
});

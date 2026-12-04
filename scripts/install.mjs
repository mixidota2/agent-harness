import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

export const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export function planInstall(home, options, repo=root) {
  if (!home || !path.isAbsolute(home)) throw Error('--home must be an absolute path');
  const plan=[];
  function add(source, destination) {
    const src=path.join(repo,source), dest=path.join(home,destination);
    if (!fs.existsSync(src)) throw Error('Missing source: '+source);
    let state='create';
    try {
      const stat=fs.lstatSync(dest);
      if (stat.isSymbolicLink() && path.resolve(path.dirname(dest),fs.readlinkSync(dest))===src) state='unchanged';
      else throw Error('Existing destination conflicts: '+dest);
    } catch(e) {if(e.code!=='ENOENT')throw e;}
    plan.push({source:src,destination:dest,state,directory:fs.statSync(src).isDirectory()});
  }
  function skill(source,name) {
    add(source,'.codex/skills/'+name);
    add(source,'.pi/agent/skills/'+name);
    if(options.claude)add(source,'.claude/skills/'+name);
  }
  if(options.skills){
    const all=fs.readdirSync(path.join(repo,'skills'),{withFileTypes:true}).filter(x=>x.isDirectory()).map(x=>x.name);
    const names=options.only ? options.only.split(',') : all;
    for(const name of names){if(!all.includes(name))throw Error('Unknown skill: '+name);skill('skills/'+name,name);}
  }
  if(options.mlSkill)skill('ml-harness/skills/ml-research','ml-research');
  if(options.pi){
    for(const name of fs.readdirSync(path.join(repo,'pi/extensions')))add('pi/extensions/'+name,'.pi/agent/extensions/'+name);
    for(const name of fs.readdirSync(path.join(repo,'pi/agents')))add('pi/agents/'+name,'.pi/agent/agents/'+name);
  }
  return plan;
}

export function applyPlan(plan) {
  // Recheck the entire plan before creating any link.
  for(const item of plan){
    let stat;try{stat=fs.lstatSync(item.destination);}catch(e){if(e.code!=='ENOENT')throw e;}
    if(item.state==='create'&&stat)throw Error('Destination changed: '+item.destination);
    if(item.state==='unchanged'&&(!stat?.isSymbolicLink()||path.resolve(path.dirname(item.destination),fs.readlinkSync(item.destination))!==item.source))throw Error('Link changed: '+item.destination);
  }
  for(const item of plan){
    if(item.state==='unchanged')continue;
    fs.mkdirSync(path.dirname(item.destination),{recursive:true});
    fs.symlinkSync(item.source,item.destination,item.directory?'dir':'file');
  }
}

if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
  const args=process.argv.slice(2), options={};let home;
  for(let i=0;i<args.length;i++){
    const arg=args[i];
    if(arg==='--home')home=args[++i];
    else if(arg==='--only')options.only=args[++i];
    else if(arg==='--skills')options.skills=true;
    else if(arg==='--pi')options.pi=true;
    else if(arg==='--ml-skill')options.mlSkill=true;
    else if(arg==='--claude')options.claude=true;
    else if(arg==='--apply')options.apply=true;
    else throw Error('Unknown argument: '+arg);
  }
  if(!options.skills&&!options.pi&&!options.mlSkill)throw Error('Select --skills, --pi, or --ml-skill');
  const plan=planInstall(home,options);
  for(const item of plan)console.log(`${item.state}: ${item.destination} -> ${item.source}`);
  if(options.apply)applyPlan(plan);else console.log('Dry run. Add --apply after reviewing.');
}

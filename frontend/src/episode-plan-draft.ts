import type { Beat } from "./episode-timing";

export type EpisodePlan = { target_seconds:number; sequence_seconds:number; style:string; beats:Beat[] };
type Difference = {field:string; mine:string; saved:string};

export function mergePlan(base:EpisodePlan, mine:EpisodePlan, saved:EpisodePlan) {
  const conflicts:Difference[]=[];
  function choose<T extends string|number>(field:string, original:T, local:T, remote:T):T {
    if (local===original) return remote;
    if (remote!==original && local!==remote) conflicts.push({field,mine:String(local),saved:String(remote)});
    return local;
  }
  const beats:Beat[]=[];
  for (let i=0;i<Math.max(mine.beats.length,saved.beats.length);i++) {
    const original=base.beats[i], local=mine.beats[i], remote=saved.beats[i];
    if (local && remote) {
      beats[i]={title:choose("Sequence "+(i+1)+" title",original?.title??"",local.title,remote.title),
        beat:choose("Sequence "+(i+1)+" beat",original?.beat??"",local.beat,remote.beat)};
    } else {
      const remaining=local || remote;
      if (remaining && (!original || remaining.title!==original.title || remaining.beat!==original.beat)) {
        beats[i]=remaining;
        if (original) conflicts.push({field:"Sequence "+(i+1),mine:local?.beat||"(removed)",saved:remote?.beat||"(removed)"});
      }
    }
  }
  return {conflicts,plan:{
    target_seconds:choose("Target runtime",base.target_seconds,mine.target_seconds,saved.target_seconds),
    sequence_seconds:choose("Sequence length",base.sequence_seconds,mine.sequence_seconds,saved.sequence_seconds),
    style:choose("Visual style",base.style,mine.style,saved.style),beats}};
}

export function allocatePlan(form:EpisodePlan, existing:number) {
  const count=Math.max(existing,Math.ceil(form.target_seconds/form.sequence_seconds));
  if (!Number.isInteger(form.target_seconds) || form.target_seconds<5 || form.target_seconds>14400 ||
      !Number.isInteger(form.sequence_seconds) || form.sequence_seconds<5 || form.sequence_seconds>200 ||
      count>Math.min(form.target_seconds,500)) return null;
  return {...form,beats:Array.from({length:count},(_,i)=>form.beats[i] || {title:"Sequence "+(i+1),beat:""})};
}

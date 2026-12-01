import { cutPositions } from "./preview-timing.ts";
type Clip={scene_id:string;trim_in?:number;trim_out:number;speed?:number;transition?:string};
type Anchor={scene_id:string;offset:number;last_start:number};
type Track={start:number;script_anchor?:Anchor|null};
type Cut={clips:Clip[];audio:Track[];settings:{fps?:number;transition?:string;transition_duration?:number}};

export function alignDialogueInCut<T extends Cut>(cut:T):T{
  if(!cut.audio.some(t=>t.script_anchor))return cut;
  const {starts}=cutPositions(cut.clips,cut.settings);
  const first=new Map<string,number>();
  cut.clips.forEach((c,i)=>{if(!first.has(c.scene_id))first.set(c.scene_id,starts[i]);});
  return {...cut,audio:cut.audio.map(t=>{
    const anchor=t.script_anchor;
    if(!anchor)return t;
    if(t.start!==anchor.last_start)return {...t,script_anchor:null};
    const shotStart=first.get(anchor.scene_id);
    if(shotStart===undefined)return t;
    const start=shotStart+anchor.offset;
    return {...t,start,script_anchor:{...anchor,last_start:start}};
  })};
}

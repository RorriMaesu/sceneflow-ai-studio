interface ClipTiming {
  trim_in?: number;
  trim_out: number;
  speed?: number;
  transition?:string;
}

// Keep exact half frames consistent with Python's round() in the exporter.
const frames=(n:number)=>n%1===.5 ? 2*Math.round(n/2) : Math.round(n);
export function cutPositions(clips: ClipTiming[],settings?:{fps?:number;transition?:string;transition_duration?:number}) {
  const starts: number[] = [];
  const fps=settings?.fps||30;
  const spans=clips.map(c=>(c.trim_out-(c.trim_in||0))/(c.speed||1));
  const units=settings ? spans.map(s=>frames(s*fps)) : spans;
  let cursor=0;
  clips.forEach((c,i)=>{
    starts.push(settings ? cursor/fps : cursor);
    cursor+=units[i];
    const transition=c.transition && c.transition!=="inherit" ? c.transition : settings?.transition||"cut";
    if(settings && transition!=="cut" && i+1<units.length){
      cursor-=Math.max(1,frames(Math.min(settings.transition_duration??.35,units[i]/fps/3,units[i+1]/fps/3)*fps));
    }
  });
  return { starts, duration: settings ? cursor/fps : cursor };
}

export function previewTracks<T extends ClipTiming & { start: number; mute?: boolean }>(
  tracks: T[], time: number, playing: boolean,
) {
  const horizon = time + (playing ? 2 : 0);
  return tracks.filter(track =>
    !track.mute && track.start <= horizon && time < track.start + track.trim_out - (track.trim_in||0),
  );
}

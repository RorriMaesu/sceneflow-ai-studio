import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Clapperboard, Film, Folder, Layers, type LucideIcon } from "lucide-react";
import { request, useConnection } from "./api";
import { PAGE_NAMES } from "./flow";
import type { Project } from "./types";

interface Catalog {
  productions: {id:string; title:string}[];
  episodes: {id:string; production_id:string; season:number; number:number; title:string}[];
  sequences: {episode_id:string; project_id:string; position:number; title:string}[];
}
type Result = {id:string; label:string; context?:string; Icon:LucideIcon; run:()=>void; keywords?:string};
type Props = {
  query:string; connected:boolean; projects:Project[]; projectId:string;
  tools:[string,LucideIcon,string][]; choose:(id:string)=>void; go:(page:string)=>void;
  openProduction:(id:string)=>void; openEpisode:(production:string,episode:string)=>void;
  close:()=>void; clear:()=>void;
};

export function StudioSearchResults({query,connected,projects,projectId,tools,choose,go,openProduction,openEpisode,close,clear}:Props) {
  const {url,token} = useConnection();
  const catalog = useQuery({queryKey:["studio-search",url,token], queryFn:()=>request<Catalog>("/api/studio-search/catalog"),
    enabled:connected, retry:false, staleTime:0});
  const productions = catalog.data?.productions || [];
  const episodes = catalog.data?.episodes || [];
  const parents = new Map(productions.map(p=>[p.id,p.title]));
  const episodeContext = (e:Catalog["episodes"][number]) => [parents.get(e.production_id),`S${e.season} E${e.number}`].filter(Boolean).join(" · ");
  const episodeById = new Map(episodes.map(e=>[e.id,e]));
  const groups:[string,Result[]][] = [
    ["Productions", productions.map(p=>({id:p.id,label:p.title,Icon:Folder,run:()=>openProduction(p.id)}))],
    ["Episodes", episodes.map(e=>({id:e.id,label:e.title,context:episodeContext(e),keywords:`season ${e.season} episode ${e.number} S${e.season}E${e.number}`,Icon:Clapperboard,run:()=>openEpisode(e.production_id,e.id)}))],
    ["Sequences", (catalog.data?.sequences || []).map(s=>{
      const ep=episodeById.get(s.episode_id);
      return {id:s.project_id,label:s.title,context:ep ? episodeContext(ep)+" · "+ep.title : undefined,
        keywords:"sequence "+s.position, Icon:Layers,run:()=>choose(s.project_id)};
    })],
    [catalog.isError ? "Videos and sequences" : "Standalone videos", projects.filter(p=>catalog.isError || !p.production_id)
      .map(p=>({id:p.id,label:p.title,Icon:Film,run:()=>choose(p.id)}))],
    ["Studio tools",tools.filter(([, ,scope])=>scope!=="video" || projects.some(p=>p.id===projectId))
      .map(([page,Icon])=>({id:page,label:PAGE_NAMES[page] || page,keywords:page,Icon,run:()=>go(page)}))],
  ];
  const words = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const matches = groups.map(([label,rows])=>({label,rows:rows.filter(row=>{
    const haystack=[row.label,row.context,row.keywords].filter(Boolean).join(" ").toLowerCase();
    return words.every(word=>haystack.includes(word));
  })})).filter(g=>g.rows.length);
  return <div className="search-results">
    {connected && catalog.isPending && <p role="status">Loading your productions…</p>}
    {catalog.isError && <p>Production folders could not load. <button onClick={()=>catalog.refetch()}>Try again</button></p>}
    {matches.map(({label,rows})=><section key={label} aria-label={label}>
      <h3>{label}</h3>
      {rows.slice(0,words.length ? 50 : 6).map(({id,label:title,context,Icon,run})=>
        <button key={id} onClick={()=>{run();close();}}><Icon size={17}/><span>{title}{context && <small>{context}</small>}</span><ArrowRight size={14}/></button>)}
      {rows.length>(words.length ? 50 : 6) && <small>Type a more specific title to see more matches.</small>}
    </section>)}
    {!matches.length && (!connected || !catalog.isPending) && <p role="status">No matches for “{query}”. <button onClick={clear}>Clear search</button></p>}
  </div>;
}

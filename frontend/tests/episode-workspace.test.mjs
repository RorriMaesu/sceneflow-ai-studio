import assert from "node:assert/strict";
import {test} from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {QueryClient,QueryClientProvider} from "@tanstack/react-query";
import {createServer} from "vite";

test("a late sequence's changed prop is actionable in the header while completed cuts stay available",async()=>{
  globalThis.location=new URL("https://studio.example/");
  globalThis.localStorage={getItem:()=>null};
  const server=await createServer({server:{middlewareMode:true,hmr:false,watch:null},optimizeDeps:{noDiscovery:true,include:[]}});
  try {
    const {EpisodeWorkspace}=await server.ssrLoadModule("/src/episode-workspace.tsx");
    const {useConnection}=await server.ssrLoadModule("/src/api.ts");
    const client=new QueryClient();
    const sequences=Array.from({length:10},(_,i)=>({
      position:i+1,title:"Sequence "+(i+1),beat:"",stage:"Finished",project_id:"p"+i,planned_shots:30,
      shot_count:1,approved_shots:1,target_seconds:120,actual_seconds:120,next_action:"download",asset_id:"a"+i,
    }));
    Object.assign(sequences[9],{stage:"Review changed story sources",next_action:"review_sources",asset_id:null,
      actual_seconds:null,source_review:{shot:"The lock turns",source:"Station key",scene_id:"lock"}});
    client.setQueryData(["episode-workflow","series","pilot",useConnection.getState().token],{
      title:"Last stop",approved:true,paused:false,revision:2,target_seconds:1200,sequence_seconds:120,
      sequences,actual_seconds:1080,
    });
    const markup=renderToStaticMarkup(createElement(QueryClientProvider,{client},
      createElement(EpisodeWorkspace,{productionId:"series",episodeId:"pilot",canUseModel:false})));
    const header=markup.match(/<header[^>]*>(.*?)<\/header>/s)?.[1];
    assert.match(header,/Next up · Sequence 10/);
    assert.match(header,/Station key changed for The lock turns/);
    assert.match(header,/<button[^>]*>Review changed story sources<\/button>/);
    assert.equal((markup.match(/<details class="episode-finished"><summary>/g)||[]).length,9);
    assert.equal((markup.match(/Download sequence MP4/g)||[]).length,9);
  } finally {await server.close();}
});

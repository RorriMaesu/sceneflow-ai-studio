import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request, useConnection } from "./api";
import "./setup.css";
import { AppUpdates } from "./app-updates";
import { ComfySetup } from "./comfy-setup";

const size = (n: number) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.ceil(n / 1e6)} MB`;
const labels: Record<string, string> = { models: "Creation tools", cache: "Temporary files", images: "Pictures", videos: "Video clips", music: "Music", speech: "Speech", effects: "Sound effects", exports: "Finished videos", backups: "Backups" };
const states: Record<string, string> = { needs_download: "1 · Download files", needs_runtime: "2 · Finish program setup", needs_test: "3 · Run a sample", setup_required: "Setup required", storage_missing: "Reconnect drive", ready: "Ready on this PC" };

export function StudioSetup({ act, done, onFirstShot, returnToShot }: { act: any; done?: () => void; onFirstShot: () => void; returnToShot: boolean }) {
  const cache = useQueryClient();
  const query = useQuery({ queryKey: ["studio-setup"], queryFn: () => request("/api/setup"), refetchInterval: 3000 });
  const pullQuery = useQuery<{ status: string; model: string; detail: string; progress: number; completed: number; total: number; error: string | null }>({
    queryKey: ["ollama-pull"],
    queryFn: () => request("/api/language-models/pull"),
    refetchInterval: q => q.state.data?.status === "downloading" ? 1500 : false,
  });
  const [busy, setBusy] = useState(false);
  const [toolQuote,setToolQuote]=useState<any>();
  const [bundleQuote,setBundleQuote]=useState<any>();
  const [quote, setQuote] = useState<any>();
  const [runtimeQuote, setRuntimeQuote] = useState<any>();
  const [sample, setSample] = useState("");
  const [updates, setUpdates] = useState<any[]>();
  const [selectedRoot, setSelectedRoot] = useState("");
  const [stagedRoutes,setStagedRoutes]=useState<Record<string,string>>({});
  const data = query.data;
  useEffect(() => { if (quote || runtimeQuote || toolQuote || bundleQuote) { const review = document.getElementById("download-review"); review?.scrollIntoView({ block: "start" }); review?.focus({ preventScroll: true }); } }, [quote, runtimeQuote,toolQuote,bundleQuote]);
  async function run(action: () => Promise<any>, message = "Setup updated.") {
    if (busy) return;
    setBusy(true);
    try { return await act(async () => { const value = await action(); await query.refetch(); return value; }, message); }
    finally { setBusy(false); }
  }
  if (query.error) return <div className="error-banner" role="alert">{query.error.message} <button onClick={() => query.refetch()}>Try again</button></div>;
  if (!data) return <p role="status">Checking your studio…</p>;
  const storage = data.storage;
  const roots = storage.roots;
  const savedIds = new Set(Object.values(storage.routes));
  const hasFolders = savedIds.size > 0;
  const savedRoots = roots.filter((r: any) => savedIds.has(r.id));
  const missingDrive = savedRoots.some((r: any) => !r.available);
  const missingRoles = storage.roles.some((role: string) => !storage.routes[role]);
  const active = data.downloads.filter((d: any) => ["queued", "downloading", "verifying", "paused", "failed"].includes(d.status));
  const chosenRoot = roots.find((r: any) => r.id === selectedRoot);
  const changes:Record<string,string> = chosenRoot
    ? Object.fromEntries(storage.roles.map((role:string)=>[role,selectedRoot]))
    : Object.fromEntries(Object.entries(stagedRoutes).filter(([role,id])=>id!==storage.routes[role]));
  const changedRoles=Object.keys(changes);
  const finalRoutes={...storage.routes,...changes};
  const unavailable=Object.values(finalRoutes).some(id=>!roots.some((r:any)=>r.id===id && r.available));
  const cancelFolders=()=>{setSelectedRoot("");setStagedRoutes({});};
  const chooseFolder=(forAll:boolean)=>run(async()=>{
    const result=await request("/api/setup/folders/choose",{});
    if(result.root && forAll){setSelectedRoot(result.root.id);setStagedRoutes({});}
  },"");
  const finish = () => run(async () => {
    if (changedRoles.length) await request("/api/setup/folders/routes", {routes:changes});
    const result = await request("/api/setup/finish", {use_recommended:storage.roles.some((role:string)=>!finalRoutes[role])});
    cancelFolders();
    done?.();
    return result;
  }, "Your studio folders are ready.");
  return <section className="studio-setup">
    <h2>Studio setup</h2>
    <section className="panel settings-panel">
      <h3>{data.setup_complete ? "Your folders" : "Where should SceneFlow save new files?"}</h3>
      <p>These folders hold new media, downloads and finished videos. Existing files stay in their current locations.</p>
      {!chosenRoot && !hasFolders && <p>Recommended folder <strong>{storage.recommended_path}</strong></p>}
      {!chosenRoot && !hasFolders && <p>If you want to use a different drive, choose another folder below.</p>}
      {!chosenRoot && savedRoots.length === 1 && <p>Current folder <strong>{savedRoots[0].path}</strong>{savedRoots[0].available && ` (${size(savedRoots[0].free_bytes)} free)`}</p>}
      {!chosenRoot && savedRoots.length > 1 && <p>You use {savedRoots.length} folders. Expand “Choose separate folders” below to see where each kind of file goes.</p>}
      {!chosenRoot && missingRoles && hasFolders && <p>File types without a folder will use <strong>{storage.recommended_path}</strong>.</p>}
      {!chosenRoot && missingDrive && <p role="alert">A saved drive is disconnected. Reconnect it, or choose a folder on an available drive.</p>}
      {changedRoles.length>0 && <p role="status">Pending folder changes for {changedRoles.map(role=>labels[role]||role).join(", ")}{chosenRoot && <> to <strong>{chosenRoot.path}</strong></>}.</p>}
      <div className="button-row">
        <button className="button primary" disabled={busy||unavailable} onClick={finish}>{chosenRoot ? "Apply folder to all categories" : changedRoles.length ? "Apply selected folder changes" : !hasFolders ? "Use recommended folder" : missingRoles ? "Complete folder setup" : data.setup_complete ? (returnToShot ? "Back to my shot" : "Back to my productions") : "Continue with saved folders"}</button>
        <button className="button" disabled={busy} onClick={()=>chooseFolder(true)}>Choose a folder for all categories</button>
        {(chosenRoot||changedRoles.length>0) && <button className="button" disabled={busy} onClick={cancelFolders}>Cancel folder change</button>}
      </div>
      <details><summary>Choose separate folders for pictures, voices, videos and more</summary>
        <button className="button" disabled={busy} onClick={()=>chooseFolder(false)}>Add a folder to the choices</button>
        {storage.roles.map((role:string)=><label key={role}>{labels[role]||role}
          <select value={finalRoutes[role]||""} disabled={busy} onChange={event=>{
            const id=event.target.value;
            setSelectedRoot("");
            setStagedRoutes(previous=>({...previous,[role]:id}));
          }}>
            <option value="" disabled>Choose a folder</option>
            {roots.map((r:any)=><option key={r.id} value={r.id} disabled={!r.available}>{r.path}{!r.available?" (missing drive)":""}</option>)}
          </select>
        </label>)}
        <p>Choose the categories to change, then apply your selection.</p>
      </details>
    </section>
    <section className="panel settings-panel first-shot-entry">
      <div><h3>Original AI footage</h3><p>Check this PC’s graphics card and models, then generate a short shot you can edit.</p></div>
      <button type="button" className="button" onClick={onFirstShot}>Make an AI shot</button>
    </section>
    <details className="panel settings-panel" open={!data.services.comfy.connected || !data.services.ollama.connected || !data.services.ollama.models?.length || undefined}>
      <summary>AI engines &amp; models (ComfyUI + Ollama)</summary>
      <p>Connect ComfyUI for images and motion, and Ollama for automatic scene planning. Both stay 100% local on your computer.</p>
      <ComfySetup onChange={() => { void query.refetch(); void cache.invalidateQueries({ queryKey: ["autopilot-readiness"] }); void cache.invalidateQueries({ queryKey: ["models"] }); }} />
      <div className="setup-tool">
        <div>
          <h4>Ollama story planner &amp; quality helper</h4>
          <span className="badge">{data.services.ollama.connected ? `${data.services.ollama.models?.length || 0} installed` : "Offline"}</span>
        </div>
        <p>
          {data.services.ollama.connected
            ? (data.services.ollama.models?.length
              ? `Ready with ${data.services.ollama.models.map((m: any) => m.name).slice(0, 4).join(", ")}.`
              : "Ollama is running, but no local story model is installed yet.")
            : "Start Ollama on this PC so Autopilot can turn your short prompt into scenes automatically."}
        </p>
        <div className="button-row">
          {!data.services.ollama.connected && (
            <button type="button" className="button primary" disabled={busy} onClick={() => run(async () => {
              const res = await request("/api/setup/ollama/start", {});
              await cache.invalidateQueries({ queryKey: ["bootstrap"] });
              await cache.invalidateQueries({ queryKey: ["autopilot-readiness"] });
              return res;
            }, "Ollama start requested.")}>Start Ollama</button>
          )}
          {!data.services.ollama.models?.length && pullQuery.data?.status !== "downloading" && (
            <button type="button" className="button primary" disabled={busy} onClick={() => run(async () => {
              const res = await request("/api/language-models/pull", { model: "qwen3.5:4b" });
              await pullQuery.refetch();
              return res;
            }, "Downloading recommended local planner (qwen3.5:4b)…")}>Download recommended planner (qwen3.5:4b)</button>
          )}
        </div>
        {pullQuery.data && pullQuery.data.status !== "idle" && (
          <div className="comfy-review">
            <p role="status">{pullQuery.data.detail} {pullQuery.data.total > 0 ? `(${Math.round((pullQuery.data.progress || 0) * 100)}% · ${size(pullQuery.data.completed)} / ${size(pullQuery.data.total)})` : ""}</p>
            {pullQuery.data.status === "downloading" && (
              <progress value={pullQuery.data.progress || 0} max={1} aria-label="Ollama model download progress" />
            )}
            {pullQuery.data.error && <p role="alert">{pullQuery.data.error}</p>}
          </div>
        )}
      </div>
      {data.memory_manager?.active && <p role="status">A creation task is using the graphics card. Other requests will wait for a safe turn.</p>}
    </details>
    {(() => {
      const tvIds = ["voices-expressive", "music", "effects"];
      const tvPacks = tvIds.map((id) => data.packs.find((p: any) => p.id === id)).filter(Boolean);
      const tvMissing = tvPacks.filter((p: any) => p.state !== "ready");
      const tvRunning = tvIds.some((id) => data.tool_setups?.some((j: any) => j.pack_id === id && ["queued", "downloading", "programs", "testing"].includes(j.status)));
      return (
        <section className="panel settings-panel">
          <h3>TV-show audio (Expressive voices · Music · Sound effects)</h3>
          <p>
            One-click setup for multi-character acting voices, background score, and scene sound effects. All pinned files are verified automatically.
          </p>
          <div className="button-row" style={{ flexWrap: "wrap", alignItems: "center" }}>
            {tvPacks.map((p: any) => (
              <span key={p.id} className="badge">
                {p.name}: {p.state === "ready" ? "Ready" : states[p.state] || p.state}
              </span>
            ))}
          </div>
          {tvMissing.length > 0 ? (
            <div className="button-row" style={{ marginTop: 10 }}>
              <button
                type="button"
                className="button primary"
                disabled={busy || !hasFolders || tvRunning}
                onClick={() => run(async () => {
                  setQuote(undefined);
                  setRuntimeQuote(undefined);
                  setToolQuote(undefined);
                  const res = await request("/api/setup/tools/bundle/tv-audio/quote", {});
                  if (!res.already_ready) setBundleQuote(res);
                  return res;
                }, "TV audio bundle size and folders checked.")}
              >
                {tvRunning ? "Setting up TV audio…" : tvMissing.length === tvPacks.length ? "Set up TV audio (one click)" : `Finish TV audio (${tvMissing.map((p: any) => p.name).join(" + ")})`}
              </button>
            </div>
          ) : (
            <p className="muted" style={{ marginTop: 8 }}>Expressive voices, music, and sound effects are all ready on this PC.</p>
          )}
        </section>
      );
    })()}
    {bundleQuote && (
      <section className="panel settings-panel" id="download-review" tabIndex={-1} aria-label="Review TV audio bundle setup">
        <h3>Install TV-show audio bundle</h3>
        <p>
          Setting up <strong>{bundleQuote.packs.map((p: any) => data.packs.find((x: any) => x.id === p.pack_id)?.name || p.pack_id).join(", ")}</strong>. Up to <strong>{size(bundleQuote.download_bytes_upper)}</strong> to download (cached files and already-installed runtimes are reused automatically).
        </p>
        {Object.entries(bundleQuote.working_bytes_by_volume || {}).map(([volume, bytes]) => (
          <p key={volume}>{volume}: allow {size(Number(bytes))} of working space, plus the storage reserve.</p>
        ))}
        <p>{bundleQuote.note}</p>
        <div className="button-row">
          <button
            className="button primary"
            disabled={busy}
            onClick={() => run(async () => {
              await request("/api/setup/tools/bundle", { quote_id: bundleQuote.id, confirm: true });
              setBundleQuote(undefined);
            }, "TV audio setup started. SceneFlow will download, verify, and test each tool in order.")}
          >
            Install &amp; test TV audio
          </button>
          <button className="button" disabled={busy} onClick={() => setBundleQuote(undefined)}>Not now</button>
        </div>
      </section>
    )}
    <details className="panel settings-panel">
      <summary>Add voices, music and other tools</summary>
      <p>You can finish setup using your existing tools. Speech, music and other additions are optional.</p>
      {!hasFolders && <p role="status">Choose your studio folders above before downloading or setting up add-on tools.</p>}
      <div className="setup-tools">
        {data.packs.map((p: any) => <article className="setup-tool" key={p.id}>
          <div><h4>{p.name}{p.id === "voices-expressive" ? " · Recommended" : ""}</h4><span className="badge">{states[p.state] || p.state}</span></div>
          <p>{p.reason}</p>
          <div className="button-row">
            {['voices-small','voices-expressive','music','effects','captions','alignment'].includes(p.id)&&p.state!=='ready'&&<button className="button primary" disabled={busy||!hasFolders||data.tool_setups?.some((j:any)=>j.pack_id===p.id&&['queued','downloading','programs','testing'].includes(j.status))} onClick={()=>run(async()=>{setQuote(undefined);setRuntimeQuote(undefined);setToolQuote(await request(`/api/setup/tools/${p.id}/quote`,{}));},'Complete setup size and folders checked.')}>Set up {p.name.toLowerCase()}</button>}
            {!p.installed && !["voices-small","voices-expressive","music","effects","captions","alignment"].includes(p.id) && <button className="button" disabled={busy || !hasFolders || ["setup_required", "storage_missing"].includes(p.state)} onClick={() => run(async () => { setRuntimeQuote(undefined);setQuote(await request(`/api/setup/packs/${p.id}/quote`, {})); }, "Download size and folder checked.")}>{p.bytes ? `Review ${size(p.bytes)} download` : "Setup required"}</button>}
            {p.state === "needs_runtime" && !["voices-small","voices-expressive","music","effects","captions","alignment"].includes(p.id) && <button className="button primary" disabled={busy || data.runtime_jobs?.some((j:any)=>["queued","installing"].includes(j.status))} onClick={() => run(async () => { setQuote(undefined);setRuntimeQuote(await request(`/api/setup/packs/${p.id}/runtime-quote`, {})); }, "Program setup checked.")}>Finish program setup</button>}
            {["needs_test","ready"].includes(p.state) && ["voices-small","voices-expressive","music","effects"].includes(p.id) && <button className="button" disabled={busy} onClick={() => run(() => request(`/api/setup/packs/${p.id}/sample`, {}), "Sample queued. You can keep using your studio while it runs.")}>{p.state === "ready" ? "Run another sample" : "Run a short sample"}</button>}
            {p.state === "ready" && ['music','effects'].includes(p.id) && <button className="button" disabled={busy} onClick={()=>run(()=>request(`/api/setup/packs/${p.id}/sample`,{seconds:p.id==='music'?180:10}),"Longer sample queued. Current limits stay in place until it passes.")}>Test {p.id==='music'?'180':'10'}-second cues</button>}
            {p.state === 'ready' && p.id === 'music' && <button className="button" disabled={busy} onClick={()=>run(()=>request('/api/setup/packs/music/sample',{vocal:true,seconds:180}),"Singing sample queued. Listen to the result before using vocals.")}>Test a 3-minute song</button>}
            {data.samples?.[p.id]?.asset_id && <button className="button" onClick={()=>run(async()=>{const v=await request(`/api/assets/${data.samples[p.id].asset_id}/ticket`,{});setSample(useConnection.getState().url+v.url);},"Sample ready to listen.")}>Listen to sample</button>}
            {data.samples?.[p.id]?.elapsed_seconds && <p>Last sample took about {Math.max(1,Math.ceil(data.samples[p.id].elapsed_seconds/60))} minute(s), including loading the tool.</p>}
            {p.id==='music'&&data.samples?.music?.tested_lengths&&<p>Tested lengths: instrumental {data.samples.music.tested_lengths.instrumental||0} s · singing {data.samples.music.tested_lengths.vocal||0} s.</p>}
            <details><summary>Tool details & repair</summary>{['voices-small','voices-expressive','music','effects','captions','alignment'].includes(p.id)&&<button className="button" disabled={busy||!hasFolders} onClick={()=>run(async()=>{setQuote(undefined);setRuntimeQuote(undefined);setToolQuote(await request(`/api/setup/tools/${p.id}/quote`,{}));},'Repair checked. Verified existing files will be reused.')}>Review repair setup</button>}<p>{p.repo} · {p.license}</p><p>Version: {p.revision.slice(0, 12)}</p><a href={p.source} target="_blank" rel="noreferrer">Official source</a></details>
          </div>
        </article>)}
      </div>
    </details>
    {toolQuote&&<section className="panel settings-panel" id="download-review" tabIndex={-1} aria-label="Review complete tool setup"><h3>Install this tool and check it works</h3><p>Up to <strong>{size(toolQuote.download_bytes_upper)}</strong> to download, including model and private program files. Verified cached files can reduce this.</p>{toolQuote.models.map((m:any)=><p key={m.pack_id}>Save model files to: {m.destination}<br/>License: {m.license} · <a href={m.source} target="_blank" rel="noreferrer">Official terms</a></p>)}{toolQuote.program&&<p>Private program folder: {toolQuote.program.destination}</p>}{Object.entries(toolQuote.working_bytes_by_volume).map(([volume,bytes])=><p key={volume}>{volume}: allow {size(Number(bytes))} of working space, plus the storage reserve.</p>)}<p>{toolQuote.note}</p><div className="button-row"><button className="button primary" disabled={busy} onClick={()=>run(async()=>{await request('/api/setup/tools',{quote_id:toolQuote.id,confirm:true});setToolQuote(undefined);},'Setup started. SceneFlow will download, verify, install and create the sample in order.')}>{toolQuote.automatic_sample?'Install and test':'Install caption tools'}</button><button className="button" disabled={busy} onClick={()=>setToolQuote(undefined)}>Not now</button></div></section>}
    {data.tool_setups?.filter((t:any)=>t.status!=='ready').map((t:any)=><section className="panel settings-panel" key={t.id}><h3>{data.packs.find((p:any)=>p.id===t.pack_id)?.name||'Tool'} setup</h3><p role="status">{t.step}</p>{t.error&&<p role="alert">{t.error}</p>}{['paused','failed'].includes(t.status)&&<button className="button" disabled={busy} onClick={()=>run(()=>request(`/api/setup/tools/${t.id}/continue`,{}),'Setup continued from saved files.')}>Continue setup</button>}{['queued','downloading','programs','testing'].includes(t.status)&&<button className="button" disabled={busy} onClick={()=>run(()=>request(`/api/setup/tools/${t.id}/pause`,{}),'Setup will pause after its current step.')}>Pause setup</button>}</section>)}
    {sample && <div className="panel"><p>Listen before using this tool in your story.</p><audio src={sample} controls /></div>}
    {runtimeQuote && <section className="panel settings-panel" id="download-review" tabIndex={-1} aria-label="Review program setup"><h3>Finish this tool’s program setup</h3><p>Up to <strong>{size(runtimeQuote.download_bytes_upper)}</strong> to download. Allow 12 GB of free working space for this step. Shared files can reduce the download.</p><p>Save to: {runtimeQuote.destination}</p><p>{runtimeQuote.note}</p><div className="button-row"><button className="button primary" disabled={busy} onClick={()=>run(async()=>{const r=await request('/api/setup/runtimes',{quote_id:runtimeQuote.id,confirm:true});setRuntimeQuote(undefined);return r;},"Program setup queued.")}>Set up this tool</button><button className="button" disabled={busy} onClick={()=>setRuntimeQuote(undefined)}>Not now</button></div></section>}
    {data.runtime_jobs?.filter((j:any)=>j.status!=="completed").map((j:any)=><section className="panel settings-panel" key={j.id}><h3>{j.runtime_id === "speech" ? "Voices" : j.runtime_id === "music" ? "Music" : j.runtime_id === "captions" ? "Captions" : "Sound effects"} program setup</h3><p role="status">{j.step}</p>{j.error && <p role="alert">{j.error}</p>}{j.status === "failed" && <p>Choose “Finish program setup” above to retry using the saved download cache.</p>}</section>)}
    {quote && <section className="panel settings-panel" id="download-review" tabIndex={-1} aria-label="Review download">
      <h3>Review this download</h3>
      <p><strong>{size(quote.download_bytes)}</strong> to download · {size(quote.pack_bytes)} installed files</p>
      <p>Save to: {quote.destination}</p><p>License: {quote.license}. <a href={quote.source} target="_blank" rel="noreferrer">Read the official model terms</a></p>
      <p>{quote.note} No photo or video generation starts with this download.</p>
      {quote.files.some((f: any) => f.runtime_code) && <p>This pack includes pinned model support code. Downloading it does not run it; runtime setup is a separate step.</p>}
      <div className="button-row"><button className="button primary" disabled={busy} onClick={() => run(async () => { const result = await request("/api/setup/downloads", { quote_id: quote.id, confirm: true }); setQuote(undefined); return result; }, "Download queued. You can keep using your studio.")}>Download these files</button><button className="button" disabled={busy} onClick={() => setQuote(undefined)}>Not now</button></div>
    </section>}
    {active.length > 0 && <section className="panel settings-panel"><h3>Downloads</h3>{active.map((d: any) => <article className="setup-tool" key={d.id}>
      <strong>{data.packs.find((p: any) => p.id === d.pack_id)?.name || d.pack_id}</strong>
      <p>{d.status} · {size(d.bytes_done)} of {size(d.bytes_total)}</p>
      <progress value={d.bytes_done} max={d.bytes_total} aria-label="Download progress" />
      {d.error && <p role="status">{d.error}</p>}
      <button className="button" disabled={busy} onClick={() => run(() => request(`/api/setup/downloads/${d.id}/${["paused", "failed"].includes(d.status) ? "resume" : "pause"}`, {}), "Download updated.")}>{["paused", "failed"].includes(d.status) ? "Resume download" : "Pause download"}</button>
    </article>)}</section>}
    <AppUpdates act={act}/>
    <details className="panel settings-panel"><summary>Creation model updates</summary>
      <p>Check for newer tools without replacing the versions used by your existing work.</p>
      <button className="button" disabled={busy} onClick={() => run(async () => setUpdates(await request("/api/setup/updates/check", {})), "Update check complete. Your tools were not changed.")}>Check for updates</button>
      {updates && updates.map((u: any) => <p key={u.pack_id}>{data.packs.find((p: any) => p.id === u.pack_id)?.name}: {u.error || (u.update_available ? "New version found — compatibility testing required before use." : "Catalog version is current.")}</p>)}
    </details>
  </section>;
}

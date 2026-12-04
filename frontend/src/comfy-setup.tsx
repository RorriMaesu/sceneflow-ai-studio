import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { request, useConnection } from "./api";
import "./comfy-setup.css";

type FileChoice = { name: string; group: string; bytes: number; path: string; on_disk: boolean; incomplete?: boolean; installed: boolean | null; url: string };
type Engine = {
  connected: boolean; address: string; version?: string; installation: string | null; model_folder: string | null;
  can_start: boolean; folder_unavailable?: boolean; models: FileChoice[]; download_bytes: number | null; disk_download_bytes?: number | null;
  catalog_bytes: number; free_bytes: number | null; portable_guide: string;
};
const gb = (n: number) => (n / 1e9).toLocaleString(undefined, { maximumFractionDigits: 1 }) + " GB";

type Review = { id: string; destination: string; free_bytes: number; reserve_bytes: number; download_bytes: number; files: {path:string}[]; conflicts:string[]; sufficient_space:boolean };
type Transfer = { id:string; status:string; bytes_done:number; bytes_total:number; destination:string; error?:string };
export function ComfySetup({ initial, onChange, allowModelDownload = true }: { initial?: Engine; onChange?: () => void; allowModelDownload?: boolean }) {
  const api = "/api/setup/comfy";
  const connection = useConnection();
  const query = useQuery({ queryKey: ["guided-comfy-setup", connection.url, connection.token],
    queryFn: () => request<Engine>(api, undefined, undefined, connection),
    initialData: initial, staleTime: 5000, refetchOnWindowFocus: false });
  const transfers = useQuery({ queryKey: ["comfy-model-download", connection.url, connection.token],
    queryFn: () => request<{job:Transfer|null}>(api + "/models/download", undefined, undefined, connection),
    refetchInterval: q => ["queued","downloading","verifying"].includes(q.state.data?.job?.status || "") ? 1800 : false });
  const [review,setReview]=useState<Review|null>(null);
  const job=transfers.data?.job;
  const active=!!job && ["queued","downloading","verifying"].includes(job.status);
  const checkedTransfer = useRef("");
  useEffect(() => {
    if (job?.status === "completed" && checkedTransfer.current !== job.id) {
      checkedTransfer.current=job.id;
      void query.refetch().then(() => onChange?.());
    }
  }, [job?.id, job?.status, query.refetch, onChange]);
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const data = query.data;
  async function run(label: string, action: () => Promise<string>) {
    if (busy) return;
    setBusy(label); setError(""); setMessage("");
    try {
      const result = await action();
      await query.refetch();
      onChange?.();
      setMessage(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The connection could not be checked.");
    } finally { setBusy(""); }
  }
  if (!data) return <section className="comfy-setup" aria-label="ComfyUI setup">{query.isError
    ? <><p role="alert">{query.error.message}</p><button className="button" onClick={() => query.refetch()}>Check ComfyUI again</button></>
    : <p role="status">Checking ComfyUI on this PC…</p>}</section>;
  const missing = data.models.filter(m => m.installed !== true);
  const refresh = () => run("Checking the connection and files…", async () => "Connection and model files checked.");
  return <section className="comfy-setup" aria-label="Connect ComfyUI and find model files">
    <h3>ComfyUI on this PC</h3>
    <p>{data.connected ? <>Connected at <strong>{data.address}</strong>.</>
      : "ComfyUI is the local program that draws the starting image and animates it."}</p>
    {!data.connected && <>
      {data.installation && <p>Installation found at <strong>{data.installation}</strong>.</p>}
      {data.folder_unavailable && <p>The chosen ComfyUI folder is unavailable. Reconnect its drive or select another copy.</p>}
      {data.can_start && <button className="button primary" disabled={!!busy} onClick={() => run("Opening ComfyUI…", async () =>
        (await request(api + "/start", {})).message)}>Start ComfyUI</button>}
      <button className="button" disabled={!!busy} onClick={() => run("Waiting for the Windows folder picker…", async () => {
        const r = await request(api + "/choose-folder", {});
        return r.selected ? "ComfyUI folder saved." : "Folder selection canceled.";
      })}>Choose an existing ComfyUI folder</button>
      {data.installation && !data.can_start && <p>Open this installation with its usual launcher. Then enter its local address below.</p>}
      {!data.installation && <p>Installing for the first time? Get the Windows package for your GPU, extract it on the drive where you want to keep your models, then select the extracted folder. <a href={data.portable_guide} target="_blank" rel="noreferrer">Official ComfyUI installation guide</a></p>}
    </>}
    <details open={!data.connected && !data.can_start || undefined}>
      <summary>{data.connected ? "Connect a different running installation" : "ComfyUI is already running"}</summary>
      <p>Enter the address displayed by ComfyUI on this computer.</p>
      <form onSubmit={e => { e.preventDefault(); void run("Connecting…", async () => {
        await request(api + "/connect", { address: address.trim() || data.address });
        return "ComfyUI connected.";
      }); }}>
        <label>Local ComfyUI address<input type="text" autoCapitalize="none" autoCorrect="off" spellCheck={false}
          value={address} placeholder={data.address} onChange={e => setAddress(e.target.value)} /></label>
        <button type="submit" className="button" disabled={!!busy}>Connect</button>
      </form>
    </details>
    <details open={allowModelDownload && ((data.connected && missing.length > 0) || (data.disk_download_bytes || 0) > 0) || undefined}>
      <summary>{data.connected && missing.length === 0 ? "View the installed model files" : "Find model files for this shot"}</summary>
      {data.download_bytes === null ? <p>{(data.disk_download_bytes || 0) > 0 ? <>About <strong>{gb(data.disk_download_bytes!)}</strong> of required model files are missing on disk. </> : <>The full set is {gb(data.catalog_bytes)}. </>}Connect ComfyUI to verify which files it can load.</p>
        : data.download_bytes > 0 ? <p>Missing from this setup: <strong>{gb(data.download_bytes)}</strong>. {allowModelDownload ? "Each link opens the publisher’s file page." : "These files require a supported graphics card."}</p>
        : <p>{missing.length ? "The files appear to be on this drive. Refresh ComfyUI after any running jobs finish, then check again." : "ComfyUI lists every model file used by this shot."}</p>}
      {data.model_folder && <p>Model folder <strong>{data.model_folder}</strong>{data.free_bytes !== null && <> · {gb(data.free_bytes)} free</>}</p>}
      {data.download_bytes !== null && data.free_bytes !== null && data.download_bytes > data.free_bytes && <p role="alert">The missing files need more space than is available here. Choose a ComfyUI installation on a drive with more room.</p>}
      {allowModelDownload && missing.length > 0 && !active && !review && <button className="button" disabled={!!busy}
        onClick={() => run("Choose the ComfyUI models folder. Checking existing files can take several minutes…", async () => {
          const result=await request(api + "/models/review", {});
          if (result.cancelled) return "Folder selection canceled.";
          setReview(result);
          return "Review the destination and size below.";
        })}>Review missing model download</button>}
      {allowModelDownload && review && <section className="comfy-review" aria-label="Review model download">
        <h4>Review model download</h4>
        <p>Save in <strong>{review.destination}</strong></p>
        <p>{gb(review.download_bytes)} left to download · {gb(review.free_bytes)} free. Studio keeps {gb(review.reserve_bytes)} free for other work.</p>
        {review.conflicts.length > 0 && <p role="alert">These files differ from the publisher’s versions. Move the files you want to keep to a separate folder and review again: {review.conflicts.join(", ")}.</p>}
        {!review.sufficient_space && <p role="alert">This drive needs more free space. Free some space or use a ComfyUI installation on a larger drive.</p>}
        {review.files.length > 0 ? <><p>Studio downloads the listed files from Comfy-Org and checks each file before installation. Partial downloads can be resumed.</p>
          <details><summary>Files in this download ({review.files.length})</summary><ul>{review.files.map(f=><li key={f.path}>{f.path}</li>)}</ul></details>
          <button className="button primary" disabled={!!busy || !!review.conflicts.length || !review.sufficient_space}
            onClick={()=>run("Starting model download…",async()=>{
              await request(api + "/models/download",{quote_id:review.id,confirm:true});
              setReview(null); await transfers.refetch();
              return "Download queued. You can leave this screen and return to it.";
            })}>Download verified model files</button></> : !review.conflicts.length && <p>All required files are already available.</p>}
        <button className="button" disabled={!!busy} onClick={()=>setReview(null)}>Close review</button>
      </section>}
      {["Starting image", "Animation"].map(group => <div key={group}><h4>{group}</h4><ul className="comfy-files">
        {data.models.filter(m => m.group === group).map(m => <li key={m.name}>
          <span>{m.name}</span><small>{m.installed ? "Available in ComfyUI" : m.incomplete ? "File size differs from the published file" : m.on_disk ? "Found on disk" : m.installed === false ? "Missing" : "Check after connecting"} · {gb(m.bytes)}</small>
          {m.installed !== true && !m.on_disk && <><small>Save in {m.path.slice(0, Math.max(m.path.lastIndexOf("/"), m.path.lastIndexOf("\\")))}</small>
            <a href={m.url} target="_blank" rel="noreferrer" aria-label={"Get " + m.name + " from the publisher"}>Get file</a></>}
        </li>)}
      </ul></div>)}
    </details>
    {job && <section className="comfy-review" aria-label="Model download progress">
      <h4>{job.status === "completed" ? "Model files installed" : "Model download"}</h4>
      <p>{job.status === "completed" ? "Check the connection and model files to continue." : job.status} · {gb(job.bytes_done)} of {gb(job.bytes_total)} · {job.destination}</p>
      {active && <><progress aria-label="Model download" value={job.bytes_done} max={job.bytes_total || 1}/>
        <button className="button" disabled={!!busy} onClick={()=>run("Pausing download…",async()=>{
          await request("/api/setup/downloads/"+job.id+"/pause",{});await transfers.refetch();return "Pause requested.";})}>Pause download</button></>}
      {job.error && <p>{job.error}</p>}
      {allowModelDownload && ["failed","paused"].includes(job.status) && <button className="button" disabled={!!busy} onClick={()=>run("Resuming download…",async()=>{
        await request("/api/setup/downloads/"+job.id+"/resume",{});await transfers.refetch();return "Download queued.";})}>Resume model download</button>}
    </section>}
    <button className="button" onClick={refresh} disabled={!!busy}>Check connection and model files</button>
    {(busy || message) && <p role="status">{busy || message}</p>}{error && <p role="alert">{error}</p>}
  </section>;
}

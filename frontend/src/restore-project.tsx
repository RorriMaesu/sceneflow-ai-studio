import { useEffect, useRef, useState } from "react";
import { request, useConnection } from "./api";
import type { Project } from "./types";
import "./restore-project.css";

export type RestoredProject = Pick<Project, "id" | "title"> & { restore_kind?: "production" | "guided_shot" };

interface Review {
  review_id: string; title: string; kind: "production" | "project"; ready: boolean; sequence_count: number;
  database_folder: string; volumes: { folders: string[]; folder: string; available: boolean; enough_space: boolean; required_bytes: number; free_bytes: number; reserve_bytes: number }[];
}
const size = (bytes: number) => bytes >= 1024 ** 3 ? (bytes / 1024 ** 3).toFixed(1) + " GiB" : Math.ceil(bytes / 1024 ** 2) + " MiB";

export function RestoreProject({ disabled = false, onRestored, label = "Open a project backup" }: {
  disabled?: boolean;
  label?: string;
  onRestored: (project: RestoredProject) => void;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [percent, setPercent] = useState<number | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const [review, setReview] = useState<Review | null>(null);
  const staged = useRef<{ id: string; url: string; token: string } | null>(null);
  const upload = useRef<XMLHttpRequest | null>(null);
  const restoring = useRef(false);
  const mounted = useRef(true);
  function discard() {
    const quote = staged.current;
    staged.current = null;
    if (quote) void request("/api/backups/" + quote.id + "/review", undefined, "DELETE", quote).catch(() => {});
  }
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      upload.current?.abort();
      if (!restoring.current) discard();
    };
  }, []);
  async function recheck(){
    const quote=staged.current;
    if(!quote || busy)return;
    setBusy(true);setError("");setStatus("Checking available space.");
    try{
      const updated=await request<Review>("/api/backups/"+quote.id+"/recheck",{},undefined,quote);
      if(mounted.current && staged.current===quote)setReview(updated);
    }catch(e){if(mounted.current)setError(e instanceof Error?e.message:"Could not check free space.");}
    finally{if(mounted.current){setBusy(false);setStatus("");}}
  }
  async function restore() {
    if (!staged.current || !review?.ready || restoring.current) return;
    const quote = staged.current;
    restoring.current = true;
    setBusy(true); setError(""); setPercent(null); setStatus("Verifying media and opening a paused copy…");
    try {
      const result = await request<RestoredProject>("/api/backups/" + quote.id + "/restore", {}, undefined, quote);
      staged.current = null;
      if (mounted.current) { setReview(null); setStatus("Opened " + result.title); onRestored(result); }
    } catch (e) {
      discard();
      if (mounted.current) {
        setReview(null);
        setError((e instanceof Error ? e.message : "The backup could not be opened.") + " Check your saved projects, then choose the ZIP again if you still need a copy.");
        setStatus("");
      }
    } finally {
      restoring.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  function openFile(file: File) {
    discard(); setReview(null);
    setError("");
    setStatus("");
    const name = file.name.toLowerCase();
    if (!name.endsWith(".zip")) {
      if (/\.(exe|msi|bat|cmd)$/.test(name)) setError("That file starts or installs the app. Choose the project backup ZIP from your original studio.");
      else if (/\.(mp4|mkv|mov|avi|webm)$/.test(name)) setError("That file is a finished movie. Choose the project backup ZIP to open the editable scenes and timeline.");
      else setError("Choose the project backup ZIP from your original studio. Leave it zipped.");
      return;
    }
    if (file.size > 10 * 1024 ** 3) {
      setError("This backup exceeds the 10 GiB limit for a SceneFlow backup.");
      return;
    }
    setBusy(true);
    setPercent(0);
    setStatus("Reading " + file.name);
    const { url, token } = useConnection.getState();
    const xhr = new XMLHttpRequest();
    upload.current = xhr;
    xhr.open("POST", url + "/api/backups/review-upload");
    xhr.setRequestHeader("Authorization", "Bearer " + token);
    xhr.setRequestHeader("Content-Type", "application/zip");
    xhr.responseType = "json";
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) setPercent(Math.floor(event.loaded * 100 / event.total));
    };
    xhr.upload.onload = () => {
      setPercent(null);
      setStatus("Checking the backup and available space…");
    };
    xhr.onerror = () => {
      setError("The studio connection closed during the review. Reopen SceneFlow on this PC, then choose the backup again.");
      setStatus("");
    };
    xhr.onload = () => {
      const result = xhr.response;
      if (xhr.status >= 200 && xhr.status < 300 && typeof result?.review_id === "string" && typeof result?.title === "string" && Array.isArray(result.volumes)) {
        staged.current = { id: result.review_id, url, token };
        setReview(result); setStatus("");
      } else {
        setStatus("");
        setError(xhr.status === 401 ? "Reopen SceneFlow on this PC to reconnect, then choose the backup again."
          : typeof result?.detail === "string" ? result.detail
          : "SceneFlow could not open this backup. Try another copy from your original studio.");
      }
    };
    xhr.onloadend = () => { upload.current = null; if (mounted.current) setBusy(false); };
    xhr.send(file);
  }

  return <div className="restore-project">
    <div className="restore-project-options">
      <button type="button" className="button" disabled={disabled || busy} onClick={() => picker.current?.click()}>{label}</button>
      <input hidden type="file" accept=".zip" ref={picker} onChange={event => {
        const file = event.target.files?.[0];
        event.target.value = "";
        if (file) openFile(file);
      }} />
      <details><summary>How to move a project</summary>
        <p>For a whole show or film, select it in the production library and choose <strong>Download whole production backup</strong>. This keeps its episodes, sequences and shared story guide together.</p>
        <p>In your original studio, open the project and expand <strong>Video settings &amp; advanced controls</strong>. Choose <strong>Download project backup</strong>. Older versions have two buttons. Choose <strong>Back up</strong> with the project name, then <strong>Download bundle</strong>.</p>
        <p>On this PC, choose <strong>{label}</strong> and select the downloaded ZIP. Review its contents and drive space, then open the editable, paused copy.</p>
      </details>
    </div>
    {review && <section className="restore-review" aria-label="Backup review">
      <h4>{review.title}</h4>
      <p>{review.kind === "production" ? `Whole production · ${review.sequence_count} sequence${review.sequence_count === 1 ? "" : "s"}` : "Editable project"} · Opens as a separate paused copy</p>
      <p>Project records: <strong>{review.database_folder}</strong></p>
      {review.volumes.map(v => <div key={v.folder} className="restore-volume">
        <strong>{(v.folders?.length ? v.folders : [v.folder]).join(", ")}</strong>
        <p>{v.available ? `${size(v.required_bytes)} to copy · ${size(v.free_bytes)} free · ${size(v.reserve_bytes)} reserved` : "Reconnect this drive before opening the backup."}</p>
        {v.available && !v.enough_space && <p>Free more space or choose another media drive in Setup.</p>}
      </div>)}
      <div className="button-row"><button type="button" className="button primary" disabled={busy || disabled || !review.ready} onClick={restore}>Open restored copy</button>
        <button type="button" className="button" disabled={busy} onClick={recheck}>Recheck space</button>
        <button type="button" className="button" disabled={busy} onClick={() => { discard(); setReview(null); setError(""); setStatus(""); }}>Cancel</button></div>
    </section>}
    {status && <div role="status">{status}</div>}
    {busy && <progress value={percent ?? undefined} max={100} aria-label="Opening project backup" />}
    {error && <p role="alert">{error}</p>}
  </div>;
}

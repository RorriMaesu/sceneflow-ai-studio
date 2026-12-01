import { useRef, useState } from "react";
import { useRecoverableDraft, DraftNotice } from "./recoverable-draft";
import { readDraft, writeDraft } from "./draft-store";
import { request } from "./api";
import { usePlanningModels } from "./api";
import { selectPlanningModel } from "./planning-models";
import type { Mode, Workflow } from "./types";
export type CreationDraftKey = "new-video" | "new-production" | `episode.${string}`;
function isCreationDraft(value: any) {
  return typeof value?.title === "string" && typeof value?.brief === "string" &&
    (value.purpose === undefined || ["short", "episode", "series", "movie", "music_video"].includes(value.purpose)) &&
    (value.mode === undefined || ["manual", "hybrid", "automatic"].includes(value.mode));
}
export function hasProductionDraft() {
  return !!readDraft(localStorage, "new-production", isCreationDraft);
}
export interface NewVideoOptions {
  purpose?: 'short'|'episode'|'series'|'movie'|'music_video';
  episodeMinutes?: number;
  sequenceSeconds?: number;
  season?: number;
  style?: string;
  requestId?: string;
  title: string;
  brief: string;
  length: number;
  shape: string;
  mode: Mode;
  model: string;
  plan: boolean;
  reference?: File;
}
export function NewVideoWizard({
  close,
  create,
  busy,
  canUseModel,
  connected,
  connecting,
  onConnect,
  problem,
  draftKey,
  productionTitle,
  openRecoveredEpisode,
  visualWorkflows = [],
}: {
  close: () => void;
  create: (v: NewVideoOptions) => Promise<any>;
  busy: boolean;
  canUseModel: boolean;
  connected: boolean;
  connecting: boolean;
  onConnect: () => void;
  problem: string;
  draftKey: CreationDraftKey;
  productionTitle?: string;
  openRecoveredEpisode: (productionId:string, episodeId:string) => void;
  visualWorkflows?: Workflow[];
}) {
  const readyVisuals = [
    ["text_to_image","still images"],["image_to_video","motion from stills"],
  ].filter(([task])=>visualWorkflows.some(w=>w.task===task && w.status==="ready")).map(([,label])=>label);
  const empty = {
    purpose: draftKey.startsWith("episode.") ? "episode" as const : draftKey === "new-production" ? "series" as const : "short" as const,
    title: "",
    brief: "",
    length: 15,
    shape: "landscape",
    mode: "hybrid" as Mode,
    model: "",
    plan: true,
    episodeMinutes: 20,
    sequenceSeconds: 120,
    season: 1,
    style: "",
    requestId: "",
    requestFingerprint: "",
  };
  const draft = useRecoverableDraft(
    draftKey,
    empty,
    0,
    isCreationDraft,
  );
  // Earlier versions saved long-form ideas with just a purpose, title and brief.
  const form = { ...empty, ...draft.value };
  const { models, isFetching } = usePlanningModels(connected && canUseModel && form.purpose === "short");
  const model = selectPlanningModel(models, form.model);
  const [reference, setReference] = useState<File>();
  const [error, setError] = useState("");
  const pending = useRef(false);
  const [checking,setChecking] = useState(false);
  type Receipt = {created:boolean;production_id:string;episode_id:string;title:string;season:number;number:number};
  const [receipt,setReceipt] = useState<Receipt|null>(null);
  const fingerprint=JSON.stringify([draftKey,form.title.trim(),form.brief.trim(),form.style,form.episodeMinutes,form.sequenceSeconds,form.season]);
  function protectAttempt(id:string,original:string) {
    const next={...form,requestId:id,requestFingerprint:original};
    // Persist the id before posting so a closed tab can identify the very same request.
    try { writeDraft(localStorage,draftKey,{version:1,value:next,baseline:empty,revision:0}); }
    catch { /* The draft notice reports unavailable browser storage. */ }
    draft.setValue(next);
  }
  async function reconcile(id:string) {
    const previous=await request<Receipt>("/api/episode-workflows/requests/"+encodeURIComponent(id));
    if (!previous.created) return false;
    setReceipt(previous);
    return true;
  }
  function openReceipt() {
    if (!receipt) return;
    if (form.requestFingerprint===fingerprint) draft.adopt(empty,0);
    else protectAttempt("",""); // Keep any edits made after the original submission.
    openRecoveredEpisode(receipt.production_id,receipt.episode_id);
    close();
  }
  async function submitEpisode() {
    if (pending.current) return;
    pending.current=true;
    setChecking(true);
    const id=form.requestId || crypto.randomUUID();
    try {
      if (form.requestId) {
        try { if (await reconcile(id)) return; }
        catch (error) {
          // Agents without receipt lookup can replay the same immutable creation request.
          if (form.requestFingerprint!==fingerprint) throw error;
        }
      }
      protectAttempt(id,form.requestId ? form.requestFingerprint : fingerprint);
      const result=await create({...form,requestId:id,model:form.model||model,title:form.title.trim()});
      if (result) { draft.adopt(empty,0); close(); return; }
      if (!await reconcile(id)) setError("The studio has no saved episode for this request yet. You can edit and retry.");
    } catch {
      setError("The studio could not confirm this request. Reconnect and check again using this draft.");
    } finally {
      pending.current=false;
      setChecking(false);
    }
  }
  const change = (key: string, value: any) =>
    draft.setValue((v) => ({ ...v, [key]: value }));

  return (
    <div className="modal-backdrop">
      <section
        className="modal wide new-video-wizard"
        role="dialog"
        aria-modal="true"
        aria-labelledby="new-title"
      >
        <button
          className="modal-close"
          aria-label="Close new project"
          onClick={close}
        >
          ×
        </button>
        <h2 id="new-title">{connected ? form.purpose === "episode" ? "Create an episode" : "What will you make?" : "Draft an idea"}</h2>
        <p>
          {connected ? "Describe your production and choose how to start." :
            "You can draft here before connecting. Connect your local studio when you're ready to create the project."}
        </p>
        {form.purpose==="episode" && form.requestId ? <div className="draft-notice">
          {receipt ? <><p role="status">Your studio created “{receipt.title}” in season {receipt.season}, episode {receipt.number}.</p>
            <button type="button" className="button primary" onClick={openReceipt}>Open created episode</button>
            {form.requestFingerprint!==fingerprint && <button type="button" className="button" onClick={()=>{
              protectAttempt("","");setReceipt(null);setError("");
            }}>Keep these edits for a separate episode</button>}</> :
            <><p role="status">This draft has a previous creation request.</p>
              <button type="button" className="button" disabled={!connected||checking||busy} onClick={async()=>{
                setChecking(true);
                try { if(!await reconcile(form.requestId)) setError("The studio has no saved episode for this request yet. You can edit and retry."); }
                catch {setError("Reconnect to your studio to check this episode request.");}
                finally {setChecking(false);}
              }}>Check previous request</button></>}
          {draft.storageError && <p role="alert">{draft.storageError}</p>}
        </div> : <DraftNotice draft={draft} savedLabel="Nothing has been created yet." />}
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!connected) return;
            setError("");
            if (!form.title.trim()) {
              setError("Give your video a name.");
              return;
            }
            if (form.purpose === "episode") { await submitEpisode(); return; }
            const result = await create({
              ...form,
              model,
              plan: form.plan && !!model,
              title: form.title.trim(),
              reference,
            });
            if (!result) {
              setError(
                "The production could not be created. Your draft is still here.",
              );
              return;
            }
            draft.adopt(empty, 0);
            close();
          }}
        >
          <fieldset style={{display:"contents"}} disabled={form.purpose==="episode" && (busy||checking)}>
          {draftKey.startsWith("episode.") ? <p>Production · {productionTitle || "New series"}</p> :
            <label>What are you making?<select disabled={!!form.requestId} value={form.purpose||'short'} onChange={e=>change('purpose',e.target.value)}><option value="short">Short video</option><option value="episode">Episode with a target runtime</option><option value="series">Show or series</option><option value="movie">Movie</option><option value="music_video">Music video</option></select></label>}
          <label>
            Name
            <input
              autoFocus
              required
              maxLength={160}
              value={form.title}
              onChange={(e) => change("title", e.target.value)}
              placeholder="For example: A magical forest at night"
            />
          </label>
          <label>
            {form.purpose === "episode" ? "Episode premise" : "What is it about?"}
            <textarea
              required={form.purpose === "episode" || ((form.purpose||'short')==='short' && form.plan && !!model)}
              maxLength={form.purpose === "episode" ? 4000 : (form.purpose||'short')==='short'?29000:12000}
              rows={3}
              value={form.brief}
              onChange={(e) => change("brief", e.target.value)}
              placeholder="Describe the characters, setting and action in everyday words."
            />
          </label>
          {form.purpose === "episode" && <>
            <label>Season<input required type="number" min={1} max={100} step={1} value={form.season||""} onChange={e=>change("season",Number(e.target.value))} /></label>
            <label>Visual style<textarea maxLength={3000} rows={2} value={form.style} onChange={e=>change("style",e.target.value)} placeholder="For example, ink-wash landscapes with a narrated voiceover" /></label>
            <div className="settings-grid">
              <label>Target runtime (minutes)<input required type="number" min="1" max="240" step="1" value={form.episodeMinutes || ""} onChange={e=>change("episodeMinutes", Number(e.target.value))} /></label>
              <label>Target per sequence<select value={form.sequenceSeconds} onChange={e=>change("sequenceSeconds",Number(e.target.value))}>
                <option value={30}>30 seconds</option><option value={60}>1 minute</option><option value={120}>2 minutes</option><option value={180}>3 minutes</option>
              </select></label>
            </div>
            {form.episodeMinutes > 0 && <p>{Math.ceil(form.episodeMinutes*60/form.sequenceSeconds)} timed sequences. Review their story beats before creating footage.</p>}
            {connected && <p>{readyVisuals.length ? "This studio lists ready workflows for "+readyVisuals.join(" and ")+". " : "You can build the episode with imported pictures, footage and recorded narration. "}For synchronized on-camera dialogue, import a recorded performance.</p>}
          </>}
          {(form.purpose||'short')==='short' && <><div className="settings-grid">
            <label>
              Approximate length
              <select
                value={form.length}
                onChange={(e) => change("length", Number(e.target.value))}
              >
                <option value={15}>15 seconds · short idea</option>
                <option value={30}>30 seconds · a small story</option>
                <option value={60}>1 minute · more scenes</option>
              </select>
            </label>
            <label>
              Video shape
              <select
                value={form.shape}
                onChange={(e) => change("shape", e.target.value)}
              >
                <option value="landscape">Wide · screens and YouTube</option>
                <option value="portrait">Tall · phone videos</option>
                <option value="square">Square</option>
              </select>
            </label>
          </div>
          <label>
            How would you like to work?
            <select
              value={form.mode}
              onChange={(e) => change("mode", e.target.value)}
            >
              <option value="hybrid">
                Assisted · review as you go (recommended)
              </option>
              <option value="automatic">
                Autopilot · continue automatically after I start
              </option>
              <option value="manual">Manual · I request each task</option>
            </select>
          </label>
          <details>
            <summary>Add a reference picture · optional</summary>
            <label>
              Picture to guide the look
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                onChange={(e) => setReference(e.target.files?.[0])}
              />
            </label>
            <p className="muted">
              Your picture stays local. Re-select it if you close or reload this
              form.
            </p>
          </details>
          <label className="check-label">
            <input
              type="checkbox"
              checked={form.plan && !!model}
              disabled={!model}
              onChange={(e) => change("plan", e.target.checked)}
            />
            Plan my scenes with the local Director
          </label>
          {connected && !model && (
            <p>
              {isFetching ? "Checking local planning models." : "You can add scenes yourself. Automatic planning needs a local text-generation model."}
            </p>
          )}
          <details>
            <summary>Advanced · story helper</summary>
            <label>
              Installed planning model
              <select
                value={model}
                disabled={!model}
                onChange={(e) => change("model", e.target.value)}
              >
                {!model && <option value="">No local planning model available</option>}
                {models.map((m) => (
                  <option key={m.name} value={m.name}>
                    {m.name}
                  </option>
                ))}
              </select>
            </label>
          </details>
          </>}
          {form.purpose !== "episode" && <p>{(form.purpose||'short')==='short' ? "The length is a planning target. Review the story before creating photos or clips. Add voices and music in Story or Edit." : "Plan your whole production first. Episodes and chapters use the same simple workflow, one manageable sequence at a time. Creating this plan starts no footage or sound."}</p>}
          {error && <p role="alert">{error} {problem}</p>}
          {!connected ? (
            <button type="button" className="button primary" onClick={onConnect} disabled={connecting}>
              {connecting ? "Connecting to Studio…" : "Connect Studio to continue"}
            </button>
          ) : <button type="submit" className="button primary" disabled={busy || checking || !!receipt}>
            {busy
              ? "Creating your production…"
              : form.purpose === "episode" ? "Create episode plan" : (form.purpose||'short')!=='short' ? "Create production" : form.plan && model
                ? "Create & plan scenes"
                : "Create video"}
          </button>}
          </fieldset>
        </form>
      </section>
    </div>
  );
}

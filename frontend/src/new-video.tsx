import { useRef, useState } from "react";
import { useRecoverableDraft, DraftNotice } from "./recoverable-draft";
import { readDraft } from "./draft-store";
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
  models,
  connected,
  connecting,
  onConnect,
  problem,
  draftKey,
  productionTitle,
  visualWorkflows = [],
}: {
  close: () => void;
  create: (v: NewVideoOptions) => Promise<any>;
  busy: boolean;
  models: any[];
  connected: boolean;
  connecting: boolean;
  onConnect: () => void;
  problem: string;
  draftKey: CreationDraftKey;
  productionTitle?: string;
  visualWorkflows?: Workflow[];
}) {
  const model = models.find((m) => !m.remote_host)?.name || "";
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
    model,
    plan: true,
    episodeMinutes: 20,
    sequenceSeconds: 120,
    style: "",
    requestId: "",
  };
  const draft = useRecoverableDraft(
    draftKey,
    empty,
    0,
    isCreationDraft,
  );
  // Earlier versions saved long-form ideas with just a purpose, title and brief.
  const form = { ...empty, ...draft.value };
  const [reference, setReference] = useState<File>();
  const [error, setError] = useState("");
  const requestId = useRef(form.requestId);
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
        <DraftNotice draft={draft} savedLabel="Nothing has been created yet." />
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!connected) return;
            setError("");
            if (!form.title.trim()) {
              setError("Give your video a name.");
              return;
            }
            if (form.purpose === "episode" && !requestId.current) {
              requestId.current = crypto.randomUUID();
              change("requestId", requestId.current);
            }
            const result = await create({
              ...form,
              requestId: requestId.current,
              model: form.model || model,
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
          {draftKey.startsWith("episode.") ? <p>Production · {productionTitle || "New series"}</p> :
            <label>What are you making?<select value={form.purpose||'short'} onChange={e=>change('purpose',e.target.value)}><option value="short">Short video</option><option value="episode">Episode with a target runtime</option><option value="series">Show or series</option><option value="movie">Movie</option><option value="music_video">Music video</option></select></label>}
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
              Your story helper is not available yet. You can create the video
              and add scenes yourself.
            </p>
          )}
          <details>
            <summary>Advanced · story helper</summary>
            <label>
              Installed planning model
              <select
                value={form.model}
                onChange={(e) => change("model", e.target.value)}
              >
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
          ) : <button type="submit" className="button primary" disabled={busy}>
            {busy
              ? "Creating your production…"
              : form.purpose === "episode" ? "Create episode plan" : (form.purpose||'short')!=='short' ? "Create production" : form.plan && model
                ? "Create & plan scenes"
                : "Create video"}
          </button>}
        </form>
      </section>
    </div>
  );
}

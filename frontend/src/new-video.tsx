import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, ChevronDown, CircleAlert, Settings2, Sparkles, SlidersHorizontal, WandSparkles, X } from "lucide-react";
import { request } from "./api";
import { useRecoverableDraft } from "./recoverable-draft";
import type { Mode } from "./types";
import "./project-entry.css";

export interface NewVideoOptions {
  request_id?: string;
  purpose?: "short" | "series" | "movie" | "music_video";
  title: string;
  brief: string;
  length: number;
  shape: string;
  mode: Mode;
  model: string;
  plan: boolean;
  reference?: File;
}

type Model = { name: string; remote_host?: string; remote_model?: string };
const formats: Record<string, string> = { landscape: "Wide", portrait: "Vertical", square: "Square" };
const modes: Record<Mode, string> = { hybrid: "Assisted", automatic: "Autopilot", manual: "Manual" };
const modeHints: Record<Mode, string> = {
  hybrid: "Studio pauses at your review points before moving between stages.",
  automatic: "Studio plans scenes (if enabled) and continues through stills, video, timeline, and MP4 export automatically.",
  manual: "You start each task yourself.",
};

const shapeDimensions: Record<string, { width: number; height: number }> = {
  portrait: { width: 256, height: 448 },
  square: { width: 384, height: 384 },
  landscape: { width: 640, height: 352 },
};

export function NewVideoWizard({ close, create, busy, models, problem }: {
  close: () => void;
  create: (options: NewVideoOptions) => Promise<unknown>;
  busy: boolean;
  models: Model[];
  problem: string;
}) {
  const localModels = models.filter(m => !m.remote_host && !m.remote_model && !m.name.endsWith("-cloud") && !m.name.includes(":cloud"));
  const empty: NewVideoOptions = {
    purpose: "short", title: "", brief: "", length: 15, shape: "landscape",
    mode: "hybrid", model: localModels[0]?.name || "", plan: true,
  };
  const draft = useRecoverableDraft("new-video", empty, 0, v =>
    typeof v?.title === "string" && typeof v?.brief === "string" && Object.hasOwn(modes, v.mode));
  const form = draft.value;
  const short = !form.purpose || form.purpose === "short";
  const model = localModels.find(m => m.name === form.model)?.name || localModels[0]?.name || "";
  const planning = short && form.plan && !!model;
  const isAutopilot = short && form.mode === "automatic";
  const dims = shapeDimensions[form.shape] || shapeDimensions.landscape;
  const readiness = useQuery<{
    ready: boolean;
    blockers: { id: string; label: string; detail: string }[];
    warnings: { id: string; label: string; detail: string }[];
  }>({
    queryKey: ["studio-autopilot-readiness", planning, model, dims.width, dims.height],
    queryFn: () => {
      const params = new URLSearchParams({
        require_llm: String(planning),
        width: String(dims.width),
        height: String(dims.height),
      });
      if (model) params.set("model", model);
      return request("/api/autopilot/readiness?" + params.toString());
    },
    enabled: isAutopilot,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const briefLimit = short ? 29000 : 12000;
  const [reference, setReference] = useState<File>();
  const fileField = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const [failed, setFailed] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const locked = busy || submitting;
  const dialog = useRef<HTMLElement>(null);

  function requestClose() {
    if (locked || submittingRef.current) return;
    if (draft.dirty && draft.storageError) setConfirmClose(true);
    else close();
  }
  useEffect(() => {
    function onEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      const dialogs = document.querySelectorAll('[role="dialog"]');
      if (dialogs[dialogs.length - 1] !== dialog.current) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      requestClose();
    }
    window.addEventListener("keydown", onEscape, true);
    return () => window.removeEventListener("keydown", onEscape, true);
  });

  function change<K extends keyof NewVideoOptions>(key: K, value: NewVideoOptions[K]) {
    setError("");
    setFailed(false);
    if (key === "purpose") setReference(undefined);
    draft.setValue(previous => ({ ...previous, request_id: previous.request_id || crypto.randomUUID(), [key]: value }));
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked || submittingRef.current) return;
    if (!form.title.trim()) return setError("Give your production a name.");
    if (planning && !form.brief.trim()) return setError("Describe one thing that happens so the Director can plan your scenes.");
    if (form.brief.length > briefLimit) return setError("Shorten the description to " + briefLimit.toLocaleString() + " characters for this format.");
    setError("");
    setFailed(false);
    const requestId = form.request_id || crypto.randomUUID();
    setConfirmClose(false);
    if (!form.request_id) draft.setValue(previous => ({ ...previous, request_id: requestId }));
    submittingRef.current = true;
    setSubmitting(true);
    try {
      const result = await create({
        ...form, request_id: requestId, title: form.title.trim(), brief: form.brief.trim(),
        model, plan: planning, reference: short ? reference : undefined,
      });
      if (!result) {
        setFailed(true);
        return;
      }
      draft.adopt(empty, 0);
      close();
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }
  return (
    <div className="modal-backdrop">
      <section ref={dialog} className="modal wide new-video-wizard project-entry" role="dialog" aria-modal="true" aria-labelledby="new-title">
        <button type="button" className="modal-close" aria-label="Close new project" disabled={locked} onClick={requestClose}><X size={18} /></button>
        <h2 id="new-title">New production</h2>
        <form onSubmit={submit}>
          <fieldset className="entry-controls" disabled={locked}>
          <div className="entry-identity">
            <label>Name
              <input data-dialog-start required maxLength={160} value={form.title} onChange={e => change("title", e.target.value)} placeholder="Untitled production" />
            </label>
            <label>Production type
              <select value={form.purpose || "short"} onChange={e => change("purpose", e.target.value as NewVideoOptions["purpose"])}>
                <option value="short">Short video</option><option value="series">Show or series</option>
                <option value="movie">Movie</option><option value="music_video">Music video</option>
              </select>
            </label>
          </div>
          <label>What happens? {!planning && <small>(optional)</small>}
            <textarea rows={3} required={planning} maxLength={briefLimit} value={form.brief} onChange={e => change("brief", e.target.value)}
              placeholder="A train arrives at an empty platform just before midnight." />
          </label>
          {short ? <>
            <div className="entry-modes">
              <span className="entry-mode-label">Production workflow</span>
              <div className="entry-mode-group" role="radiogroup" aria-label="Production workflow" aria-describedby="entry-mode-hint">
                {(["hybrid", "automatic", "manual"] as const).map((modeId) => (
                  <button
                    key={modeId}
                    type="button"
                    role="radio"
                    aria-checked={form.mode === modeId}
                    className={"entry-mode-choice" + (form.mode === modeId ? " selected" : "")}
                    onClick={() => change("mode", modeId)}
                  >
                    {modeId === "automatic" ? <Sparkles size={15} aria-hidden="true" /> : modeId === "hybrid" ? <WandSparkles size={15} aria-hidden="true" /> : <SlidersHorizontal size={15} aria-hidden="true" />}
                    <strong>{modes[modeId]}</strong>
                  </button>
                ))}
              </div>
              <small id="entry-mode-hint">{modeHints[form.mode]}</small>
            </div>
            <details className="entry-options">
              <summary><Settings2 size={17} aria-hidden="true" /><span>Format and options<small>{formats[form.shape]} · {form.length} seconds{model ? ` · ${model}` : ""}</small></span><ChevronDown size={16} aria-hidden="true" /></summary>
              <div className="entry-fields">
                <label>Planning length
                  <select value={form.length} onChange={e => change("length", Number(e.target.value))}>
                    <option value={15}>15 seconds</option><option value={30}>30 seconds</option><option value={60}>1 minute</option>
                  </select>
                </label>
                <label>Video shape
                  <select value={form.shape} onChange={e => change("shape", e.target.value)}>
                    {Object.entries(formats).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                  </select>
                </label>
                <label className="entry-wide">Reference picture <small>(optional)</small>
                  <input ref={fileField} type="file" accept="image/png,image/jpeg,image/webp" onChange={e => setReference(e.target.files?.[0])} />
                  <small>Choose the file again if you close this form.</small>
                </label>
                {localModels.length > 1 && <label className="entry-wide">Story planning model
                  <select value={model} onChange={e => change("model", e.target.value)}>
                    {localModels.map(m => <option key={m.name}>{m.name}</option>)}
                  </select>
                </label>}
              </div>
            </details>
            {model ? <label className="check-label entry-plan">
              <input type="checkbox" checked={planning} onChange={e => change("plan", e.target.checked)} />
              <span>
                Plan scenes with the Director
                <small>
                  {isAutopilot
                    ? "Autopilot applies the plan and runs stills, video, timeline, and MP4 export automatically."
                    : "You review the proposed scenes before creating footage."}
                </small>
              </span>
            </label> : <p className="entry-note">
              {isAutopilot
                ? "No local Ollama story model is connected. You can still create this Autopilot project, add scenes on the Storyboard, and click Start Autopilot."
                : "You can add scenes by hand. Connect a local story model to have the Director draft them."}
            </p>}
            {isAutopilot && readiness.data && (
              <div className={"entry-readiness " + (readiness.data.ready ? "ready" : "blocked")} role={readiness.data.ready ? "status" : "alert"}>
                {readiness.data.ready ? (
                  <><CheckCircle2 size={15} aria-hidden="true" /><span>Autopilot readiness checks passed ({dims.width}×{dims.height}).</span></>
                ) : (
                  <><CircleAlert size={15} aria-hidden="true" /><div><strong>Autopilot setup needs attention before starting:</strong><span>{readiness.data.blockers[0]?.detail} You can still create the project and fix this on the Storyboard.</span></div></>
                )}
              </div>
            )}
          </> : <p className="entry-note">{form.purpose === "music_video" ? "You’ll open an edit where you can add your song." : "You’ll start with a production plan and add episodes or chapters as you go."}</p>}
          {(error || failed) && <p className="entry-error" role="alert">{error || problem || "Studio could not create this production. Your draft is still here."}</p>}
          <div className="entry-submit">
            <span data-unprotected={draft.dirty && draft.storageError && !submitting ? "true" : undefined} role={draft.storageError ? "alert" : "status"}>{draft.storageError || (draft.dirty ? "Draft saved in this browser" : "")}</span>
            <button type="submit" className="button primary" disabled={locked}>
              {locked
                ? "Creating…"
                : isAutopilot && planning
                  ? "Create & start Autopilot"
                  : planning
                    ? "Create & plan scenes"
                    : short
                      ? "Create video"
                      : "Create production"}
              <ArrowRight size={16} aria-hidden="true" />
            </button>
          </div>
          </fieldset>
        </form>
        {confirmClose && !locked && <div className="entry-close-confirm" role="group" aria-label="Discard unsaved draft">
          <p>This browser couldn’t save your draft. Discard it and close?</p>
          <button type="button" autoFocus className="button" onClick={() => setConfirmClose(false)}>Keep editing</button>
          <button type="button" className="button" onClick={() => { draft.discard(); close(); }}>Discard and close</button>
        </div>}
        {draft.dirty && <button type="button" className="entry-reset" disabled={locked} onClick={() => {
          draft.discard();
          setReference(undefined);
          if (fileField.current) fileField.current.value = "";
          setConfirmClose(false);
          setError("");
          setFailed(false);
        }}>Clear draft</button>}
      </section>
    </div>
  );
}

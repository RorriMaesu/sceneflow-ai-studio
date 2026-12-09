import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, ChevronDown, CircleAlert, LoaderCircle, Settings2, Sparkles, SlidersHorizontal, WandSparkles, X } from "lucide-react";
import { request } from "./api";
import { titleFromBrief } from "./flow";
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
  chain_style_reference?: boolean;
  auto_audio?: boolean;
  auto_captions?: boolean;
  audio_style?: "dialogue" | "narration" | "silent_music";
  reference?: File;
  references?: File[];
}

const BRIEF_TEMPLATES = [
  { label: "Rainy midnight pier", brief: "A glowing brass lantern sways on a quiet wooden pier during gentle midnight rain, mist drifting over dark harbor reflections." },
  { label: "Cozy coffee morning", brief: "Golden sunrise spills across a quiet oak cafe counter as warm steam spirals above a fresh cup of espresso." },
  { label: "Minimalist showcase", brief: "Studio-lit sleek wireless headphones rotating on dark brushed slate with subtle rim lighting and crisp shadows." },
];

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
  const defaultsQuery = useQuery<any>({
    queryKey: ["model-defaults"],
    queryFn: () => request("/api/model-defaults"),
    staleTime: 15000,
    refetchOnWindowFocus: false,
  });
  const defaultsData = defaultsQuery.data;
  const recommendedLlm = defaultsData?.recommended?.llm || localModels[0]?.name || "";
  const completionModels: Model[] = defaultsData?.choices?.llm?.length ? defaultsData.choices.llm : localModels;
  const expressiveQualified = !!defaultsData?.audio_packs?.["voices-expressive"]?.qualified;
  const voicesQualified = !!(expressiveQualified || defaultsData?.audio_packs?.["voices-small"]?.qualified);
  const audioQualified = !!(voicesQualified || defaultsData?.audio_packs?.music?.qualified);
  const defaultConfiguredLlm = defaultsData?.settings?.default_llm || "auto";
  const defaultConfiguredMode: Mode = defaultsData?.settings?.default_mode || "hybrid";
  const defaultChainStyle = !!defaultsData?.settings?.default_chain_style_reference;
  const defaultAutoAudio = defaultsData?.settings?.default_auto_audio !== false;
  const defaultAutoCaptions = defaultsData?.settings?.default_auto_captions !== false;
  const defaultAudioStyle: "dialogue" | "narration" | "silent_music" = defaultsData?.settings?.default_audio_style || "dialogue";
  const empty: NewVideoOptions = {
    purpose: "short", title: "", brief: "", length: 15, shape: "landscape",
    mode: defaultConfiguredMode, model: defaultConfiguredLlm, plan: true,
    chain_style_reference: defaultChainStyle,
    auto_audio: defaultAutoAudio,
    auto_captions: defaultAutoCaptions,
    audio_style: defaultAudioStyle,
  };
  const draft = useRecoverableDraft("new-video", empty, 0, v =>
    typeof v?.title === "string" && typeof v?.brief === "string" && Object.hasOwn(modes, v.mode));
  const form = draft.value;
  useEffect(() => {
    if (!defaultsData?.settings || draft.dirty || form.request_id) return;
    if (
      form.mode !== defaultConfiguredMode ||
      form.chain_style_reference !== defaultChainStyle ||
      form.auto_audio !== defaultAutoAudio ||
      form.auto_captions !== defaultAutoCaptions ||
      form.audio_style !== defaultAudioStyle
    ) {
      draft.adopt({
        ...empty,
        mode: defaultConfiguredMode,
        chain_style_reference: defaultChainStyle,
        auto_audio: defaultAutoAudio,
        auto_captions: defaultAutoCaptions,
        audio_style: defaultAudioStyle,
      }, 0);
    }
  }, [defaultConfiguredMode, defaultChainStyle, defaultAutoAudio, defaultAutoCaptions, defaultAudioStyle]);
  const short = !form.purpose || form.purpose === "short";
  const hasAnyModel = completionModels.length > 0;
  const model =
    !form.model || form.model === "auto"
      ? "auto"
      : completionModels.find(m => m.name === form.model)?.name || "auto";
  const resolvedModelName = model === "auto" ? recommendedLlm : model;
  const planning = short && form.plan && hasAnyModel;
  const isAutopilot = short && form.mode === "automatic";
  const dims = shapeDimensions[form.shape] || shapeDimensions.landscape;
  const readiness = useQuery<{
    ready: boolean;
    comfy_can_start?: boolean;
    models_download_bytes?: number | null;
    storage_can_recommend?: boolean;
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
  const [references, setReferences] = useState<File[]>([]);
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
    if (key === "purpose") setReferences([]);
    draft.setValue(previous => ({ ...previous, request_id: previous.request_id || crypto.randomUUID(), [key]: value }));
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked || submittingRef.current) return;
    const resolvedTitle = form.title.trim() || (form.brief.trim() ? titleFromBrief(form.brief) : "");
    if (!resolvedTitle) return setError("Give your production a name or describe what happens.");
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
        ...form, request_id: requestId, title: resolvedTitle, brief: form.brief.trim(),
        model, plan: planning,
        reference: short ? references[0] : undefined,
        references: short && references.length ? references : undefined,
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
            <label>Name <small>(optional)</small>
              <input data-dialog-start maxLength={160} value={form.title} onChange={e => change("title", e.target.value)} placeholder="Auto-named from description" />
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
          {short && (
            <div className="quick-starters" aria-label="Sample prompts">
              {BRIEF_TEMPLATES.map(tpl => (
                <button key={tpl.label} type="button" className="quick-starter-chip" onClick={() => change("brief", tpl.brief)}>
                  {tpl.label}
                </button>
              ))}
            </div>
          )}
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
            {isAutopilot && (
              <div className="entry-autopilot-toggles">
                <label className="check-label entry-wide">
                  <input
                    type="checkbox"
                    checked={!!form.chain_style_reference}
                    onChange={e => change("chain_style_reference", e.target.checked)}
                  />
                  <span>
                    Keep consistent look across scenes
                    <small>Uses Scene 1&apos;s generated photo as reference for scenes 2+ (when no custom picture is chosen).</small>
                  </span>
                </label>
                <label className="check-label entry-wide">
                  <input
                    type="checkbox"
                    disabled={!audioQualified}
                    checked={audioQualified && form.auto_audio !== false}
                    onChange={e => change("auto_audio", e.target.checked)}
                  />
                  <span>
                    Include AI dialogue, music &amp; SFX automatically
                    <small>
                      {expressiveQualified
                        ? "Plans a recurring character cast with expressive acting voices, ducked score, and sound effects."
                        : audioQualified
                          ? "Plans a recurring cast with preset voices, ducked score, and SFX. Add Expressive voices in Setup (one click) for acting cues."
                          : "Open Setup & downloads → Set up TV audio (one click) to unlock automatic cast voices, music, and SFX."}
                    </small>
                  </span>
                </label>
                {audioQualified && form.auto_audio !== false && (
                  <label className="entry-wide">
                    Audio style
                    <select
                      value={form.audio_style || defaultAudioStyle}
                      onChange={e => change("audio_style", e.target.value as "dialogue" | "narration" | "silent_music")}
                    >
                      <option value="dialogue">TV Dialogue &amp; Cast (multi-character banter)</option>
                      <option value="narration">Narrated Voiceover (single storyteller)</option>
                      <option value="silent_music">Music &amp; SFX Only (no speech)</option>
                    </select>
                  </label>
                )}
                {voicesQualified && form.auto_audio !== false && (form.audio_style || defaultAudioStyle) !== "silent_music" && (
                  <label className="check-label entry-wide">
                    <input
                      type="checkbox"
                      checked={form.auto_captions !== false}
                      onChange={e => change("auto_captions", e.target.checked)}
                    />
                    <span>
                      Include synced MP4 subtitles
                      <small>Builds speaker-labeled subtitles automatically from generated cast dialogue.</small>
                    </span>
                  </label>
                )}
              </div>
            )}
            <details className="entry-options">
              <summary><Settings2 size={17} aria-hidden="true" /><span>Format and options<small>{formats[form.shape]} · {form.length >= 60 ? `${Math.round(form.length / 60)} min` : `${form.length}s`}{resolvedModelName ? ` · ${model === "auto" ? `Auto (${resolvedModelName})` : model}` : ""}{references.length ? ` · ${references.length} ref photo${references.length > 1 ? "s" : ""}` : ""}</small></span><ChevronDown size={16} aria-hidden="true" /></summary>
              <div className="entry-fields">
                <label>Planning length
                  <select value={form.length} onChange={e => change("length", Number(e.target.value))}>
                    <option value={15}>15 seconds</option><option value={30}>30 seconds</option><option value={60}>1 minute</option><option value={180}>3 minutes</option><option value={300}>5 minutes</option><option value={600}>10 minute episode</option>
                  </select>
                </label>
                <label>Video shape
                  <select value={form.shape} onChange={e => change("shape", e.target.value)}>
                    {Object.entries(formats).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                  </select>
                </label>
                <label className="entry-wide">Reference pictures <small>(optional · up to 3)</small>
                  <input ref={fileField} type="file" multiple accept="image/png,image/jpeg,image/webp" onChange={e => setReferences(Array.from(e.target.files || []).slice(0, 3))} />
                  <small>{references.length ? `${references.map(f => f.name).join(", ")}` : "Choose images again if you close this form."}</small>
                </label>
                {hasAnyModel && <label className="entry-wide">Story planning model
                  <select value={model} onChange={e => change("model", e.target.value)}>
                    <option value="auto">
                      Auto{recommendedLlm ? ` · ${recommendedLlm}` : " · most efficient"}
                    </option>
                    {completionModels.map(m => <option key={m.name} value={m.name}>{m.name}</option>)}
                  </select>
                  <small>Image, video, QA, and voice defaults can be customized anytime in Settings.</small>
                </label>}
              </div>
            </details>
            {hasAnyModel ? <label className="check-label entry-plan">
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
            {isAutopilot && readiness.isLoading && (
              <div className="entry-readiness" role="status">
                <LoaderCircle className="spin" size={15} aria-hidden="true" />
                <span>Checking Autopilot readiness ({dims.width}×{dims.height})…</span>
              </div>
            )}
            {isAutopilot && readiness.data && (() => {
              const autoStartable =
                !readiness.data.ready &&
                readiness.data.comfy_can_start &&
                !(readiness.data.models_download_bytes && readiness.data.models_download_bytes > 0) &&
                readiness.data.blockers.every(b => b.id === "engine" || b.id === "models");
              return (
                <div className={"entry-readiness " + (readiness.data.ready || autoStartable ? "ready" : "blocked")} role={readiness.data.ready || autoStartable ? "status" : "alert"}>
                  {readiness.data.ready ? (
                    <><CheckCircle2 size={15} aria-hidden="true" /><span>Autopilot readiness checks passed ({dims.width}×{dims.height}).</span></>
                  ) : autoStartable ? (
                    <><Sparkles size={15} aria-hidden="true" /><div><strong>Ready to launch:</strong><span>ComfyUI is installed on this PC and Studio will start it automatically when creating this Autopilot video.</span></div></>
                  ) : (
                    <><CircleAlert size={15} aria-hidden="true" /><div><strong>Autopilot setup needs attention before starting:</strong><span>{readiness.data.blockers[0]?.detail} You can still create the project and finish setup on the Storyboard.</span></div></>
                  )}
                </div>
              );
            })()}
          </> : <p className="entry-note">{form.purpose === "music_video" ? "You’ll open an edit where you can add your song. Sequences inside it can use Assisted or Autopilot mode." : "You’ll start with a production plan and add episodes or chapters as you go. Each sequence can run in Autopilot or Assisted mode."}</p>}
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
          setReferences([]);
          if (fileField.current) fileField.current.value = "";
          setConfirmClose(false);
          setError("");
          setFailed(false);
        }}>Clear draft</button>}
      </section>
    </div>
  );
}

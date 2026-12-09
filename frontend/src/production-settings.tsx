import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { request } from "./api";
import type { Project, Workflow } from "./types";
import { useRecoverableDraft, DraftNotice } from "./recoverable-draft";

const FALLBACK_WORKFLOWS = [
  { id: "qwen-image-21", name: "Qwen Image 2.1 · INT8", task: "text_to_image", status: "unavailable" },
  { id: "qwen-image-21-reference", name: "Qwen Image 2.1 · References & correction", task: "text_to_image", status: "unavailable" },
  { id: "wan22-i2v", name: "Wan 2.2 · I2V A14B FP8", task: "image_to_video", status: "unavailable" },
  { id: "wan22-first-last", name: "Wan 2.2 · First & last frame", task: "image_to_video", status: "unavailable" },
];

export function ProductionSettings({
  project,
  workflows,
  models,
  storyServiceConnected,
  act,
}: {
  project: Project;
  workflows: Workflow[];
  models: any[];
  storyServiceConnected: boolean;
  act: any;
}) {
  const draft = useRecoverableDraft(
    "settings." + project.id,
    { settings: project.settings, brief: project.brief },
    project.revision,
    (v) => !!v?.settings && typeof v?.brief === "string",
  );
  const values = draft.value.settings,
    brief = draft.value.brief,
    dirty = draft.dirty,
    base = draft.revision;
  const setValues = (next: import("react").SetStateAction<typeof values>) =>
    draft.setValue((v) => ({
      ...v,
      settings: typeof next === "function" ? next(v.settings) : next,
    }));
  const setBrief = (brief: string) => draft.setValue((v) => ({ ...v, brief }));
  const [expanded, setExpanded] = useState(false);
  const defaultsQuery = useQuery<any>({
    queryKey: ["model-defaults"],
    queryFn: () => request("/api/model-defaults"),
    enabled: expanded,
    staleTime: 60000,
  });
  const set = (key: string, value: any) => {
    setValues((v) => ({ ...v, [key]: value }));
  };
  const builtinLimits: Record<string, { name: string; multiple: number; max_width: number; max_height: number }> = {
    "qwen-image-21": { name: "Qwen Image 2.1 · INT8", multiple: 32, max_width: 2048, max_height: 2048 },
    "qwen-image-21-reference": { name: "Qwen Image 2.1 · References & correction", multiple: 32, max_width: 2048, max_height: 2048 },
    "wan22-i2v": { name: "Wan 2.2 · I2V A14B FP8", multiple: 16, max_width: 832, max_height: 480 },
    "wan22-first-last": { name: "Wan 2.2 · First & last frame", multiple: 16, max_width: 832, max_height: 480 },
  };
  const constraintFor = (workflowId: string | undefined) => {
    const effectiveId = !workflowId || workflowId === "auto" ? undefined : workflowId;
    const lookupId = effectiveId;
    if (!lookupId) return null;
    const found = workflows.find((w) => w.id === lookupId);
    if (found?.constraints) {
      return {
        name: found.name,
        multiple: Number(found.constraints.multiple || 16),
        max_width: Number(found.constraints.max_width || 2048),
        max_height: Number(found.constraints.max_height || 2048),
      };
    }
    return builtinLimits[lookupId] || null;
  };
  const defaultsData = defaultsQuery.data;
  const rec = defaultsData?.recommended;
  const widthVal = Number(values.width || 640);
  const heightVal = Number(values.height || 352);
  const effectiveImgId = values.image_workflow === "auto" || !values.image_workflow ? (rec?.image_workflow || "qwen-image-21") : values.image_workflow;
  const effectiveVidId = values.video_workflow === "auto" || !values.video_workflow ? (rec?.video_workflow || "wan22-i2v") : values.video_workflow;
  const imageLimits = constraintFor(effectiveImgId);
  const videoLimits = constraintFor(effectiveVidId);
  let resolutionError = "";
  let resolutionWarning = "";
  if (imageLimits) {
    if (widthVal % imageLimits.multiple || heightVal % imageLimits.multiple) {
      resolutionError = `Resolution ${widthVal}×${heightVal} must be divisible by ${imageLimits.multiple} for ${imageLimits.name}.`;
    } else if (widthVal > imageLimits.max_width || heightVal > imageLimits.max_height) {
      resolutionError = `Resolution ${widthVal}×${heightVal} exceeds ${imageLimits.name}'s maximum ${imageLimits.max_width}×${imageLimits.max_height}.`;
    }
  }
  if (!resolutionError && videoLimits) {
    const videoMsg =
      widthVal % videoLimits.multiple || heightVal % videoLimits.multiple
        ? `Resolution ${widthVal}×${heightVal} must be divisible by ${videoLimits.multiple} for ${videoLimits.name}.`
        : widthVal > videoLimits.max_width || heightVal > videoLimits.max_height
          ? `Resolution ${widthVal}×${heightVal} exceeds ${videoLimits.name}'s maximum ${videoLimits.max_width}×${videoLimits.max_height}.`
          : "";
    if (videoMsg) {
      if (project.mode === "manual") resolutionWarning = videoMsg + " Stills-only generation still works in Manual mode.";
      else resolutionError = videoMsg;
    }
  }
  const isAutopilot = project.mode === "automatic";
  const llmOptions = defaultsData?.choices?.llm || models.filter((m) => !m.remote_host && !m.remote_model);
  const visionOptions = defaultsData?.choices?.qa_model || [];
  const mergedWorkflows = (kind: "image" | "video") => {
    const task = kind === "image" ? "text_to_image" : "image_to_video";
    const fromDefaults = defaultsData?.choices?.[kind + "_workflow"] || [];
    if (fromDefaults.length) return fromDefaults;
    const live = workflows.filter((w) => w.task === task);
    const byId = new Map(live.map((w) => [w.id, w]));
    for (const fb of FALLBACK_WORKFLOWS.filter((w) => w.task === task)) {
      if (!byId.has(fb.id)) byId.set(fb.id, fb as any);
    }
    return Array.from(byId.values());
  };
  const currentPreset =
    widthVal === 512 && heightVal === 288 && Number(values.image_steps) === 12
      ? "fast"
      : widthVal === 640 && heightVal === 352 && Number(values.image_steps) === 8
        ? "draft"
        : widthVal === 640 && heightVal === 352 && Number(values.image_steps) === 20
          ? "reference"
          : widthVal === 640 && heightVal === 352 && Number(values.image_steps) === 25
            ? "detail"
            : widthVal === 832 && heightVal === 480 && Number(values.image_steps) === 25
              ? "larger"
              : "";
  const llmSelected = values.llm || "auto";
  const qaSelected = values.qa_model || "auto";
  const imgSelected = values.image_workflow || "auto";
  const vidSelected = values.video_workflow || "auto";
  const imgList = mergedWorkflows("image");
  const vidList = mergedWorkflows("video");
  const imgAutoLabel = imgList.find((w: any) => w.id === (rec?.image_workflow || "qwen-image-21"))?.name || "Qwen Image 2.1 · INT8";
  const vidAutoLabel = vidList.find((w: any) => w.id === (rec?.video_workflow || "wan22-i2v"))?.name || "Wan 2.2 · I2V A14B FP8";
  return (
    <details className="panel production-settings" onToggle={e => setExpanded(e.currentTarget.open)}>
      <summary>
        Production settings · models, approvals & creative brief
      </summary>
      <DraftNotice draft={draft} />
      <div className="settings-grid">
        <label>
          Creative brief
          <textarea
            rows={3}
            value={brief}
            onChange={(e) => {
              setBrief(e.target.value);
            }}
          />
        </label>
        <p>Edit style and character references in Look & photos.</p>
        <label>
          Planning model
          <select
            value={llmSelected}
            onChange={(e) => set("llm", e.target.value)}
          >
            <option value="auto">
              Auto{rec?.llm ? ` · ${rec.llm}` : " · most efficient"}
            </option>
            {llmSelected !== "auto" && !llmOptions.some((m: any) => m.name === llmSelected) && (
              <option value={llmSelected}>{llmSelected}</option>
            )}
            {llmOptions.map((m: any) => (
              <option key={m.name} value={m.name}>{m.name}</option>
            ))}
          </select>
        </label>
        {(["image", "video"] as const).map((kind) => {
          const list = kind === "image" ? imgList : vidList;
          const val = kind === "image" ? imgSelected : vidSelected;
          const autoName = kind === "image" ? imgAutoLabel : vidAutoLabel;
          return (
            <label key={kind}>
              {kind === "image" ? "Still-image" : "Video"} workflow
              <select
                value={val}
                onChange={(e) => set(kind + "_workflow", e.target.value)}
              >
                <option value="auto">
                  Auto · {autoName}
                </option>
                {list.map((w: any) => (
                  <option
                    key={w.id}
                    value={w.id}
                  >
                    {w.name}
                    {w.status !== "ready" ? " · verify with ComfyUI" : ""}
                  </option>
                ))}
              </select>
            </label>
          );
        })}
        <label>
          Generation preset
          <select
            value={currentPreset}
            onChange={(e) => {
              const presets: any = {
                fast: { width: 512, height: 288, image_steps: 12 },
                draft: { width: 640, height: 352, image_steps: 8 },
                reference: { width: 640, height: 352, image_steps: 20 },
                detail: { width: 640, height: 352, image_steps: 25 },
                larger: { width: 832, height: 480, image_steps: 25 },
              };
              if (presets[e.target.value]) {
                setValues((v) => ({ ...v, ...presets[e.target.value] }));
              }
            }}
          >
            <option value="">Custom ({widthVal}×{heightVal} · {values.image_steps} steps)</option>
            <option value="fast">Fast &amp; light · 512×288 · 12 steps</option>
            <option value="draft">Quick proof · 640×352 · 8 steps</option>
            <option value="reference">Standard balanced · 640×352 · 20 steps</option>
            <option value="detail">More image detail · 640×352 · 25 steps</option>
            <option value="larger">High resolution · 832×480 · 25 steps</option>
          </select>
        </label>
        <label>
          Vision QA model
          <select
            value={qaSelected}
            onChange={(e) => set("qa_model", e.target.value)}
          >
            <option value="auto">
              Auto{rec?.qa_model ? ` · ${rec.qa_model}` : " · most efficient vision"}
            </option>
            {qaSelected !== "auto" && !visionOptions.some((m: any) => m.name === qaSelected) && (
              <option value={qaSelected}>{qaSelected}</option>
            )}
            {visionOptions.map((m: any) => (
              <option key={m.name} value={m.name}>{m.name}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="quality-settings">
        <label className="check-label">
          <input
            type="checkbox"
            checked={!!values.qa_enabled}
            onChange={(e) => set("qa_enabled", e.target.checked)}
          />{" "}
          AI Quality Control — {values.qa_enabled ? "On" : "Off"}
        </label>
        <p className="muted">
          Optional local visual review checks generated photos and clips before approving them. Manual approval always wins.{" "}
          {!storyServiceConnected
            ? "Start Ollama to choose a local visual review model."
            : ""}
        </p>
        <label className="check-label">
          <input
            type="checkbox"
            checked={!!values.chain_style_reference}
            onChange={(e) => set("chain_style_reference", e.target.checked)}
          />{" "}
          Keep consistent look across scenes (chain Scene 1 photo to scenes 2+)
        </label>
        {(() => {
          const audioReady = !!(
            defaultsData?.audio_packs?.["voices-expressive"]?.qualified ||
            defaultsData?.audio_packs?.["voices-small"]?.qualified ||
            defaultsData?.audio_packs?.music?.qualified
          );
          return (
            <>
              <label className="check-label">
                <input
                  type="checkbox"
                  disabled={!audioReady && !values.auto_audio}
                  checked={!!values.auto_audio}
                  onChange={(e) => set("auto_audio", e.target.checked)}
                />{" "}
                Include AI dialogue, music &amp; SFX automatically
                {!audioReady && !values.auto_audio ? " (run voice/music sample test in Setup first)" : ""}
              </label>
              <label>
                Audio style
                <select
                  value={values.audio_style || "dialogue"}
                  onChange={(e) => set("audio_style", e.target.value)}
                >
                  <option value="dialogue">TV Dialogue &amp; Cast (multi-character banter)</option>
                  <option value="narration">Narrated Voiceover (single storyteller)</option>
                  <option value="silent_music">Music &amp; SFX Only (no speech)</option>
                </select>
              </label>
            </>
          );
        })()}
      </div>
      <details className="production-expert">
        <summary>Expert tuning · dimensions, retries, budget &amp; review rules</summary>
        <div className="settings-grid">
          <label>
            Still candidates
            <input
              type="number"
              min={1}
              max={4}
              value={values.candidates}
              onChange={(e) => set("candidates", Number(e.target.value))}
            />
          </label>
          <label>
            Image steps
            <input
              type="number"
              min={1}
              max={60}
              value={values.image_steps}
              onChange={(e) => set("image_steps", Number(e.target.value))}
            />
          </label>
          <label>
            Attempts per new video stage
            <input
              type="number"
              min={1}
              max={4}
              value={values.video_attempts || 1}
              onChange={(e) => set("video_attempts", Number(e.target.value))}
            />
          </label>
          <label>
            Native width
            <input
              type="number"
              min={64}
              max={2048}
              step={32}
              value={values.width}
              onChange={(e) => set("width", Number(e.target.value))}
            />
          </label>
          <label>
            Native height
            <input
              type="number"
              min={64}
              max={2048}
              step={32}
              value={values.height}
              onChange={(e) => set("height", Number(e.target.value))}
            />
          </label>
          <label>
            Maximum quality retries
            <input
              type="number"
              min={0}
              max={2}
              value={values.max_retries ?? 2}
              onChange={(e) => set("max_retries", Number(e.target.value))}
            />
          </label>
          <label>
            Elapsed production budget (minutes, 0 = unlimited)
            <input
              type="number"
              min={0}
              max={1440}
              value={values.run_budget_minutes || 0}
              onChange={(e) => set("run_budget_minutes", Number(e.target.value))}
            />
          </label>
          <label>
            When an automatic job fails
            <select
              value={values.failure_policy || "continue"}
              onChange={(e) => set("failure_policy", e.target.value)}
            >
              <option value="continue">Continue independent scenes</option>
              <option value="stop">Pause this production for review</option>
              <option value="partial">
                Continue, then export a labeled partial preview
              </option>
            </select>
          </label>
        </div>
        <div className={"settings-grid" + (values.qa_enabled ? "" : " quality-controls-disabled")}>
          <label>
            Rubric
            <select
              disabled={!values.qa_enabled}
              value={values.qa_rubric || "balanced"}
              onChange={(e) => set("qa_rubric", e.target.value)}
            >
              {["lenient", "balanced", "strict"].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            Still review
            <select
              disabled={!values.qa_enabled}
              value={values.qa_image_mode || "every"}
              onChange={(e) => set("qa_image_mode", e.target.value)}
            >
              {["every", "selected", "suspicious", "off"].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            Video review
            <select
              disabled={!values.qa_enabled}
              value={values.qa_video_mode || "every"}
              onChange={(e) => set("qa_video_mode", e.target.value)}
            >
              {["every", "suspicious", "off"].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label className="check-label">
            <input
              type="checkbox"
              disabled={!values.qa_enabled}
              checked={values.qa_auto !== false}
              onChange={(e) => set("qa_auto", e.target.checked)}
            />{" "}
            Run checks automatically when enabled
          </label>
          <label className="check-label">
            <input
              type="checkbox"
              disabled={!values.qa_enabled}
              checked={!!values.qa_regenerate}
              onChange={(e) => set("qa_regenerate", e.target.checked)}
            />{" "}
            Retry actionable visual failures (maximum two per stage)
          </label>
        </div>
        <p className="muted">
          Assisted pauses at the checked reviews. Autopilot uses technically valid
          takes (and AI Quality Control if enabled); Manual launches only work you
          request. An active render keeps its saved inputs.
        </p>
        <p className="muted">
          The budget includes loading, waiting and review time. It is checked
          before a new automatic job; an active render finishes. Resume starts a
          fresh budget window. Draft settings trade detail for speed; larger
          presets require local measurement.
        </p>
        {isAutopilot ? (
          <p className="muted">
            Manual review gates are inactive in Autopilot mode. Autopilot continues
            automatically without manual review pauses unless AI Quality Control
            flags a result.
          </p>
        ) : (
          <div className="button-row">
            {["storyboard", "prompts", "image", "video", "timeline"].map((g) => (
              <label key={g} className="check-label">
                <input
                  type="checkbox"
                  checked={!!values.gates?.[g]}
                  onChange={(e) =>
                    set("gates", { ...values.gates, [g]: e.target.checked })
                  }
                />{" "}
                Review {g}
              </label>
            ))}
          </div>
        )}
        <div className="button-row">
          <label className="check-label">
            <input
              type="checkbox"
              checked={!!values.auto_export}
              onChange={(e) => set("auto_export", e.target.checked)}
            />{" "}
            Export automatically when reviews are clear
          </label>
        </div>
      </details>
      {resolutionError && <p role="alert">{resolutionError}</p>}
      {resolutionWarning && <p role="status">{resolutionWarning}</p>}
      {dirty && project.revision > base && (
        <p role="alert">
          The project changed elsewhere. Reload these controls before replacing
          newer settings.
        </p>
      )}
      <div className="button-row">
        <button
          className="button primary"
          disabled={!dirty || draft.conflict || !!resolutionError}
          onClick={() =>
            act(async () => {
              const p = await request(
                `/api/projects/${project.id}`,
                { revision: base, brief, settings: values },
                "PATCH",
              );
              draft.adopt({ settings: p.settings, brief: p.brief }, p.revision);
            }, "Production settings saved.")
          }
        >
          Save production settings
        </button>
        {!isAutopilot && (
          <button
            className="button"
            onClick={() =>
              act(
                () => request(`/api/projects/${project.id}/approve-planning`, {}),
                "Current storyboard and prompts approved.",
              )
            }
          >
            Approve current storyboard & prompts
          </button>
        )}
      </div>
    </details>
  );
}

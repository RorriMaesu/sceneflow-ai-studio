import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request, useConnection } from "./api";
import { NotificationSettings } from "./studio-care";
import { MaintenancePanel } from "./maintenance-panel";
import type { Bootstrap } from "./types";

interface ModelDefaultsResponse {
  ollama_connected: boolean;
  gpu?: { name?: string; total?: number };
  settings: {
    default_mode?: "hybrid" | "automatic" | "manual";
    default_llm: string;
    default_image_workflow: string;
    default_video_workflow: string;
    default_qa_model: string;
    default_qa_enabled: boolean;
    default_voice: string;
    default_audio_style?: "dialogue" | "narration" | "silent_music";
    default_chain_style_reference?: boolean;
    default_auto_audio?: boolean;
    default_auto_captions?: boolean;
    default_step_down_on_oom?: boolean;
  };
  recommended: {
    llm: string | null;
    image_workflow: string;
    video_workflow: string;
    qa_model: string | null;
    voice: string;
  };
  choices: {
    llm: { name: string; size: number; capabilities: string[] }[];
    qa_model: { name: string; size: number; capabilities: string[] }[];
    image_workflow: { id: string; name: string; status: string; reasons: string[]; tested: boolean }[];
    video_workflow: { id: string; name: string; status: string; reasons: string[]; tested: boolean }[];
    voice: { id: string; label: string }[];
  };
  audio_packs: Record<string, { id: string; name: string; state: string; ready: boolean }>;
}

const fmtGb = (bytes?: number) =>
  bytes ? ` · ${(bytes / 1e9).toFixed(1)} GB` : "";

export function FriendlySettings({
  data,
  act,
  onPair,
  go,
}: {
  data?: Bootstrap;
  act: any;
  onPair: () => void;
  go: (p: string) => void;
  project?: any;
}) {
  const cache = useQueryClient();
  const [comfy, setComfy] = useState(
      data?.settings.comfy_url || "http://127.0.0.1:8188",
    ),
    [ollama, setOllama] = useState(
      data?.settings.ollama_url || "http://127.0.0.1:11434",
    ),
    [invite, setInvite] = useState<{link: string; expires: number} | null>(null),
    [copyMessage, setCopyMessage] = useState(""),
    [diagnostics, setDiagnostics] = useState<any>();
  const session = useConnection(s => s.token);
  const defaults = useQuery<ModelDefaultsResponse>({
    queryKey: ["model-defaults", session],
    queryFn: () => request("/api/model-defaults"),
    enabled: !!data && !!session,
    staleTime: 15000,
  });
  useEffect(() => { setInvite(null); setCopyMessage(""); }, [session]);
  useEffect(() => {
    if (!invite) return;
    const timer = window.setTimeout(() => {
      setInvite(null);
      setCopyMessage("The link expired. Create a new one when you need it.");
    }, Math.max(0, invite.expires - Date.now()));
    return () => window.clearTimeout(timer);
  }, [invite]);
  const modelData = defaults.data;
  const saveDefaultSetting = (patch: Record<string, unknown>, message: string) =>
    act(async () => {
      await request("/api/settings", patch, "PATCH");
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["model-defaults"] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness"] }),
        cache.invalidateQueries({ queryKey: ["studio-autopilot-readiness"] }),
      ]);
    }, message);
  const rec = modelData?.recommended;
  const cfg = modelData?.settings;
  const llmValue = cfg?.default_llm || data?.settings.default_llm || "auto";
  const imgValue = cfg?.default_image_workflow || data?.settings.default_image_workflow || "auto";
  const vidValue = cfg?.default_video_workflow || data?.settings.default_video_workflow || "auto";
  const qaValue = cfg?.default_qa_model || data?.settings.default_qa_model || "auto";
  const qaOn = cfg?.default_qa_enabled ?? !!data?.settings.default_qa_enabled;
  const voiceValue = cfg?.default_voice || data?.settings.default_voice || "Ryan";
  const imgRecName = modelData?.choices.image_workflow.find(w => w.id === rec?.image_workflow)?.name || rec?.image_workflow || "Qwen Image 2.1";
  const vidRecName = modelData?.choices.video_workflow.find(w => w.id === rec?.video_workflow)?.name || rec?.video_workflow || "Wan 2.2 · I2V";
  return (
    <section className="friendly-settings">
      <h1>Settings</h1>
      <p>
        Choose your default AI models by task, manage notifications, and inspect local Studio connections.
      </p>
      {data && (
        <section className="panel settings-panel" aria-label="AI models by task">
          <h2>AI models &amp; defaults by task</h2>
          <p>
            Every task defaults automatically to the most efficient model verified on this PC. Override any task below for new projects and Autopilot.
          </p>
          {defaults.isLoading ? (
            <p role="status">Inspecting installed local models…</p>
          ) : modelData ? (
            <>
              <div className="settings-grid">
                <label>
                  Default workflow for new videos
                  <select
                    value={modelData.settings.default_mode || "hybrid"}
                    onChange={(e) => saveDefaultSetting({ default_mode: e.target.value }, "Default workflow mode saved.")}
                  >
                    <option value="hybrid">Assisted · review between stages</option>
                    <option value="automatic">Autopilot · plan to MP4 automatically</option>
                    <option value="manual">Manual · start each task yourself</option>
                  </select>
                </label>
                <label>
                  Story planning &amp; AI Director
                  <select
                    value={llmValue}
                    onChange={(e) => saveDefaultSetting({ default_llm: e.target.value }, "Default planning model saved.")}
                  >
                    <option value="auto">
                      Auto{rec?.llm ? ` · ${rec.llm}` : " · most efficient"}
                    </option>
                    {llmValue !== "auto" && !modelData.choices.llm.some(m => m.name === llmValue) && (
                      <option value={llmValue}>{llmValue} · currently unavailable</option>
                    )}
                    {modelData.choices.llm.map((m) => (
                      <option key={m.name} value={m.name}>
                        {m.name}{fmtGb(m.size)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Still-image generation
                  <select
                    value={imgValue}
                    onChange={(e) => saveDefaultSetting({ default_image_workflow: e.target.value }, "Default image workflow saved.")}
                  >
                    <option value="auto">
                      Auto · {imgRecName}
                    </option>
                    {modelData.choices.image_workflow.map((w) => (
                      <option key={w.id} value={w.id}>
                        {w.name}{w.status !== "ready" ? " · verify with ComfyUI" : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Video animation
                  <select
                    value={vidValue}
                    onChange={(e) => saveDefaultSetting({ default_video_workflow: e.target.value }, "Default video workflow saved.")}
                  >
                    <option value="auto">
                      Auto · {vidRecName}
                    </option>
                    {modelData.choices.video_workflow.map((w) => (
                      <option key={w.id} value={w.id}>
                        {w.name}{w.status !== "ready" ? " · verify with ComfyUI" : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  AI Visual Quality Control (QA)
                  <select
                    value={qaValue}
                    onChange={(e) => saveDefaultSetting({ default_qa_model: e.target.value }, "Default vision QA model saved.")}
                  >
                    <option value="auto">
                      Auto{rec?.qa_model ? ` · ${rec.qa_model}` : " · most efficient vision"}
                    </option>
                    {qaValue !== "auto" && !modelData.choices.qa_model.some(m => m.name === qaValue) && (
                      <option value={qaValue}>{qaValue} · currently unavailable</option>
                    )}
                    {modelData.choices.qa_model.map((m) => (
                      <option key={m.name} value={m.name}>
                        {m.name}{fmtGb(m.size)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Voiceover narrator
                  <select
                    value={voiceValue}
                    onChange={(e) => saveDefaultSetting({ default_voice: e.target.value }, "Default narrator voice saved.")}
                  >
                    {modelData.choices.voice.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.id} · {v.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Default audio style
                  <select
                    value={cfg?.default_audio_style || "dialogue"}
                    onChange={(e) => saveDefaultSetting({ default_audio_style: e.target.value }, "Default audio style saved.")}
                  >
                    <option value="dialogue">TV Dialogue &amp; Cast</option>
                    <option value="narration">Narrated Voiceover</option>
                    <option value="silent_music">Music &amp; SFX Only</option>
                  </select>
                </label>
              </div>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={qaOn}
                  onChange={(e) => saveDefaultSetting({ default_qa_enabled: e.target.checked }, "Default AI Quality Control preference saved.")}
                />
                Enable AI Quality Control automatically on new projects
              </label>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={!!cfg?.default_chain_style_reference}
                  onChange={(e) => saveDefaultSetting({ default_chain_style_reference: e.target.checked }, "Consistent look default saved.")}
                />
                Keep consistent look across scenes by default (chain Scene 1 photo to scenes 2+)
              </label>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={cfg?.default_auto_audio !== false}
                  onChange={(e) => saveDefaultSetting({ default_auto_audio: e.target.checked }, "Automatic narration & music default saved.")}
                />
                Include AI narration &amp; background music automatically when audio tools are ready
              </label>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={cfg?.default_auto_captions !== false}
                  onChange={(e) => saveDefaultSetting({ default_auto_captions: e.target.checked }, "Automatic subtitles default saved.")}
                />
                Include synced MP4 subtitles automatically for narrated Autopilot videos
              </label>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={cfg?.default_step_down_on_oom !== false}
                  onChange={(e) => saveDefaultSetting({ default_step_down_on_oom: e.target.checked }, "Automatic low-VRAM recovery preference saved.")}
                />
                Automatically retry lighter (512×288) if GPU memory runs out
              </label>
              <p className="muted">
                Audio packs: Voices ({modelData.audio_packs["voices-small"]?.ready ? "ready" : "not set up"}) · Expressive voices ({modelData.audio_packs["voices-expressive"]?.ready ? "ready" : "not set up"}) · Music ({modelData.audio_packs.music?.ready ? "ready" : "not set up"}) · Sound effects ({modelData.audio_packs.effects?.ready ? "ready" : "not set up"}).
              </p>
              <div className="button-row">
                <button className="button" onClick={() => go("Model Library")}>Open model library</button>
                <button className="button" onClick={() => go("Setup")}>Manage downloads &amp; folders</button>
              </div>
            </>
          ) : (
            <p className="muted">Could not inspect local models right now.</p>
          )}
        </section>
      )}
      {data && <section className="panel settings-panel"><h2>Creation tools and folders</h2><p>Add voices, music and other tools, choose where files go, and check for updates.</p><button className="button" onClick={() => go("Setup")}>Open setup & downloads</button></section>}
      <section className="panel settings-panel">
        <h2>Notifications</h2>
        <p>Choose how you would like to hear when work finishes.</p>
        <NotificationSettings />
        <label className="check-label">
          <input
            type="checkbox"
            checked={!!data?.settings.desktop_notifications}
            disabled={!data}
            onChange={(e) =>
              act(
                () =>
                  request(
                    "/api/settings",
                    { desktop_notifications: e.target.checked },
                    "PATCH",
                  ),
                "Tray notification preference saved.",
              )
            }
          />
          Windows tray alerts when the browser is closed
        </label>
        <p>
          Tray alerts require START_TRAY.bat to be running. Windows may suppress
          alerts according to its notification settings.
        </p>
      </section>
      <section className="panel settings-panel">
        <h2>Your local connection</h2>
        <p>
          {data
            ? "Connected. To use another browser on this PC, create a private, one-use link."
            : "Open your SceneFlow shortcut on this PC. The browser it opens connects automatically."}
        </p>
        <div className="button-row">
          {!data && <button className="button" onClick={onPair}>Connect this browser</button>}
          {data && <button className="button" onClick={() => act(async () => {
            const { code, expires_in } = await request("/api/session/pair-code", {});
            const link = new URL("/", useConnection.getState().url);
            link.hash = new URLSearchParams({ pair: code }).toString();
            setInvite({link: link.href, expires: Date.now() + (expires_in || 600) * 1000});
            setCopyMessage("");
          }, "Your one-use link is ready below.")}>Create a connection link</button>}
          <button className="button" onClick={() => go("Help")}>
            Help me connect
          </button>
        </div>
        {invite && data && <div className="pair-invitation">
          <label>Private connection link<input readOnly value={invite.link} onFocus={e => e.currentTarget.select()} /></label>
          <p>Paste this link into the address bar of another browser on this PC. It works once and expires in 10 minutes.</p>
          <button className="button" onClick={async () => {
            try {
              await navigator.clipboard.writeText(invite.link);
              setCopyMessage("Link copied. Open the other browser and paste it in its address bar.");
            } catch { setCopyMessage("Select the link above and press Ctrl+C to copy it."); }
          }}>Copy link</button>
        </div>}
        {data && copyMessage && <p role="status">{copyMessage}</p>}
        <details>
          <summary>Advanced connection addresses</summary>
          <label>
            Photo and video service address
            <input value={comfy} onChange={(e) => setComfy(e.target.value)} />
          </label>
          <label>
            Story helper address
            <input value={ollama} onChange={(e) => setOllama(e.target.value)} />
          </label>
          <button
            className="button"
            disabled={!data}
            onClick={() =>
              act(
                () =>
                  request(
                    "/api/settings",
                    { comfy_url: comfy, ollama_url: ollama },
                    "PATCH",
                  ),
                "Connection addresses saved.",
              )
            }
          >
            Save connection addresses
          </button>
        </details>
      </section>
      <details className="panel settings-panel">
        <summary>Advanced tools, storage & troubleshooting</summary>
        <p>
          These controls are available when you need to diagnose a problem or
          manage installed tools.
        </p>
        <button className="button" onClick={() => go("Model Library")}>
          Open model library
        </button>
        <MaintenancePanel data={data} act={act} maintenanceOnly />
        <div className="button-row">
          <button
            className="button"
            disabled={!data}
            onClick={() =>
              act(
                async () => setDiagnostics(await request("/api/diagnostics")),
                "Studio check complete.",
              )
            }
          >
            Check studio setup
          </button>
          <button
            className="button"
            disabled={!diagnostics}
            onClick={() => {
              const url = URL.createObjectURL(
                new Blob([JSON.stringify(diagnostics, null, 2)], {
                  type: "application/json",
                }),
              );
              const link = document.createElement("a");
              link.href = url;
              link.download = "SceneFlow-diagnostics.json";
              link.click();
              setTimeout(() => URL.revokeObjectURL(url), 1000);
            }}
          >
            Download support report
          </button>
        </div>
        {diagnostics && (
          <details>
            <summary>Support report details</summary>
            <pre>{JSON.stringify(diagnostics, null, 2)}</pre>
          </details>
        )}
        <div className="setting-row">
          <div>
            <h3>Disconnect this browser</h3>
            <p>
              Your saved videos remain on this computer. You will need a fresh
              pairing code to reconnect.
            </p>
          </div>
          <button
            className="button"
            onClick={() =>
              act(async () => {
                await request("/api/session/revoke", {});
                useConnection.getState().disconnect();
              }, "This browser was disconnected.")
            }
          >
            Disconnect this browser
          </button>
        </div>
      </details>
      <p className="muted">
        SceneFlow {data?.version || ""} · Projects, media and models stay local.
        Source updates are published separately.
      </p>
    </section>
  );
}

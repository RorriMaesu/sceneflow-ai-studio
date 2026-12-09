import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { createRoot } from "react-dom/client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  AudioLines,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Clapperboard,
  Clock,
  Command,
  Copy,
  Download,
  Edit3,
  ExternalLink,
  Eye,
  Film,
  Folder,
  GraduationCap,
  Grid2X2,
  Image as ImageIcon,
  Layers,
  Link2,
  LoaderCircle,
  Lock,
  Menu,
  MessageCircle,
  Monitor,
  MoreHorizontal,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Save,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Upload,
  Video,
  Volume2,
  WandSparkles,
  X,
  Zap,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { readPairingInput } from "./pairing";
import { readPreference, writePreference } from "./browser-preferences";
import { RestoreProject, type RestoredProject } from "./restore-project";
import { consumeLaunchPairCode, initialPairCode, localAgentUrl, request, upload, useConnection } from "./api";
import type {
  Asset,
  Bootstrap,
  Job,
  Mode,
  Project,
  Scene,
  Workflow,
} from "./types";
import "./style.css";
import "./onboarding.css";
import { ProductionSettings } from "./production-settings";
import { TimelineEditor } from "./timeline-editor";
import { BackupPanel, WorkflowImporter, SceneHistory } from "./tools-panels";
import { AssetQuality } from "./quality-panel";
import { ProductionInsights } from "./production-insights";
import { ProjectStatus } from "./project-status";
import { useRecoverableDraft, DraftNotice } from "./recoverable-draft";
import { DirectorProposal } from "./director-proposal";
import { SaveVideoPage } from "./save-video";
import { ActivityPage } from "./activity-page";
import type { ActivityTarget } from "./activity-target";
import { StudioSearch } from "./studio-search";
import { FriendlySettings } from "./settings-page";
import { StudioSetup } from "./studio-setup";
import { ComfySetup } from "./comfy-setup";
import { SoundStudio } from "./sound-studio";
import { ProductionsHub,ProductionNavigator } from './productions';
import { TimingCaptions } from './timing-captions';
import { ProjectSteps, NextStep, StoryGuide, HelpPage } from "./guided-project";
import { PAGE_NAMES, STEPS, sceneCountForTarget, titleFromBrief } from "./flow";
import { NewVideoWizard } from "./new-video";
import { StudioHome } from "./studio-home";
import { StudioTutorial, getTutorialSummary } from "./studio-tutorial";
import type { TutorialSelection } from "./studio-tutorial";
import { FIRST_SHOT_PAGE, TUTORIAL_PAGE, useStudioPage, lastProjectStep } from "./tutorial-route";
import { FirstShot } from "./first-shot";
import { practiceRequestId } from "./practice-request";
import type { NewVideoOptions } from "./new-video";
import { MaintenancePanel } from "./maintenance-panel";
import {
  ReadinessCoach,
  NotificationSettings,
  StudioBoundary,
  useCompletionNotifications,
} from "./studio-care";
import {
  VisualBible,
  CorrectionCanvas,
  CandidateReview,
  SceneKeyframes,
} from "./continuity-panel";

const client = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});
const NAV: [string, LucideIcon, string][] = [
  ["Overview", Grid2X2, "workspace"],
  ["Generation Queue", Activity, "workspace"],
  [TUTORIAL_PAGE, GraduationCap, "studio"],
  ["Help", MessageCircle, "studio"],
  ["Setup", SlidersHorizontal, "studio"],
  ["Settings", SettingsIcon, "studio"],
];
const SEARCH_NAV: [string, LucideIcon, string][] = [
  ...NAV,
  [FIRST_SHOT_PAGE, WandSparkles, "studio"],
  ["Storyboard", Layers, "video"],
  ["Image Studio", ImageIcon, "video"],
  ["Video Studio", Video, "video"],
  ["Timeline", Film, "video"],
  ["Exports", Download, "video"],
  ["AI Director", Sparkles, "video"],
  ["Model Library", Clapperboard, "studio"],
];
const MODES: { id: Mode; name: string; description: string }[] = [
  {
    id: "automatic",
    name: "Autopilot",
    description:
      "Autopilot creates your scenes and continues automatically. You can pause or review any result.",
  },
  {
    id: "hybrid",
    name: "Assisted",
    description:
      "Assisted creates your video and waits at your chosen review points.",
  },
  {
    id: "manual",
    name: "Manual",
    description: "Manual starts only the work you request.",
  },
];
const fmt = (n: number) => (n ? `${(n / 1073741824).toFixed(1)} GB` : "—");
const short = (s: string) =>
  s
    .replaceAll("_", " ")
    .replace("image to video", "Video")
    .replace("text to image", "Still");
const phase = import.meta.env.VITE_PHASE || "SceneFlow Studio";
const featurePhase = Number(import.meta.env.VITE_FEATURE_PHASE || 25);
function Button({
  children,
  onClick,
  primary = false,
  disabled = false,
  title = "",
  className = "",
  type = "button",
  ...rest
}: {
  children: React.ReactNode;
  onClick?: () => void;
  primary?: boolean;
  disabled?: boolean;
  title?: string;
  className?: string;
  type?: "submit" | "button";
} & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...rest}
      type={type}
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={`${primary ? "button primary" : "button"} ${className}`}
    >
      {children}
    </button>
  );
}
function Badge({
  children,
  tone = "",
}: {
  children: React.ReactNode;
  tone?: string;
}) {
  return <span className={`badge ${tone}`}>{children}</span>;
}
function Empty({
  icon: Icon = Clapperboard,
  title,
  description,
  action,
}: {
  icon?: LucideIcon;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-symbol">
        <Icon size={28} />
      </div>
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  );
}

function Media({
  asset,
  className = "",
  controls = false,
  label,
}: {
  asset?: Pick<Asset, "id" | "kind">;
  className?: string;
  controls?: boolean;
  label?: string;
}) {
  const playback = useRef({ time: 0, playing: false });
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    playback.current = { time: 0, playing: false };
    setFailed(false);
  }, [asset?.id]);
  const mediaEvents = {
    onTimeUpdate: (e: React.SyntheticEvent<HTMLMediaElement>) => {
      playback.current.time = e.currentTarget.currentTime;
    },
    onPlay: () => {
      playback.current.playing = true;
    },
    onPause: (e: React.SyntheticEvent<HTMLMediaElement>) => {
      if (e.currentTarget.readyState > 1) playback.current.playing = false;
    },
    onLoadedMetadata: (e: React.SyntheticEvent<HTMLMediaElement>) => {
      const element = e.currentTarget;
      if (playback.current.time > 0 && Number.isFinite(element.duration))
        element.currentTime = Math.min(
          playback.current.time,
          Math.max(0, element.duration - 0.05),
        );
      if (playback.current.playing) element.play().catch(() => {});
      setFailed(false);
    },
    onError: () => setFailed(true),
  };
  const { data, refetch, isError } = useQuery({
    queryKey: ["media", asset?.id],
    queryFn: () =>
      request<{ url: string }>(`/api/assets/${asset!.id}/ticket`, {}),
    enabled: !!asset,
    staleTime: 25 * 60 * 1000,
    refetchInterval: 25 * 60 * 1000,
  });
  if (failed || (asset && isError))
    return (
      <div className="media-placeholder">
        <p>Preview unavailable. Restore missing media or refresh its access.</p>
        <button
          className="button"
          onClick={() => {
            void refetch().then((result) => {
              if (result.data) setFailed(false);
            });
          }}
        >
          Refresh preview
        </button>
      </div>
    );
  if (!asset || !data)
    return (
      <div className={`media-placeholder ${className}`}>
        <ImageIcon size={24} />
      </div>
    );
  const source =
    useConnection.getState().url +
    data.url +
    (asset.kind === "image" && !controls ? "&thumbnail=true" : "");
  return asset.kind === "video" || asset.kind === "export" ? (
    <video
      {...mediaEvents}
      className={className}
      src={source}
      controls={controls}
      aria-label={label}
      muted={!controls}
      playsInline
      preload="metadata"
    />
  ) : asset.kind === "audio" ? (
    <audio {...mediaEvents} src={source} controls />
  ) : (
    <img className={className} src={source} alt={label || "Scene asset"} />
  );
}

function ActionProblem({message,origin,dismiss,help}:{message:string;origin:HTMLElement|null;dismiss:()=>void;help:()=>void}){
  const [host,setHost]=useState<HTMLElement|null>(null);
  const banner=useRef<HTMLDivElement>(null);
  React.useLayoutEffect(()=>{
    const anchor=origin?.closest(".button-row,button,label");
    if(!anchor?.isConnected || !anchor.closest("main") || anchor.closest("[role=dialog]"))return;
    const slot=document.createElement("div");
    anchor.after(slot);
    setHost(slot);
    return ()=>{slot.remove();};
  },[origin,message]);
  React.useLayoutEffect(()=>{
    if(document.querySelector("[role=dialog]"))return;
    banner.current?.focus({preventScroll:true});
    banner.current?.scrollIntoView({block:"nearest"});
  },[host,message]);
  const content=<div className="problem-banner" role="alert" ref={banner} tabIndex={-1}>
    <strong>{message}</strong><div className="button-row">
      <button className="button" onClick={()=>{dismiss();if(origin?.isConnected)origin.focus();}}>Dismiss</button>
      <button className="button" onClick={()=>{dismiss();help();}}>Help</button>
    </div></div>;
  return host?.isConnected ? createPortal(content,host) : content;
}

function Studio() {
  const cache = useQueryClient();
  const connection = useConnection();
  const { page, routeProject, setPage, closeTutorial } = useStudioPage();
  const active = routeProject || readPreference("sceneflow.project") || "";
  const [selected, setSelected] = useState("");
  const [taskTarget, setTaskTarget] = useState<ActivityTarget>();
  const [pairOpen, setPairOpen] = useState(!!initialPairCode);
  const [launchCode, setLaunchCode] = useState(initialPairCode);
  const afterPair = useRef<(() => void) | null>(null);
  const practiceToShow = useRef("");
  const previewSeek=useRef<((time:number)=>void)|null>(null);
  const [newOpen, setNewOpen] = useState(false);
  const starterAttempt = useRef<{ storageKey: string; id: string } | null>(null);
  const [productionFocus,setProductionFocus]=useState('');
  const [restoredShot, setRestoredShot] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [toast, setToast] = useState<{ text: string; tone?: "success" | "warning" | "error" } | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);
  const [problem, setProblem] = useState("");
  const problemOrigin=useRef<HTMLElement|null>(null);
  const [busy, setBusy] = useState(false);
  const [autopilotLaunchingId, setAutopilotLaunchingId] = useState("");
  const actionBusy=useRef(false);
  const modeTargetRef = useRef<{ id: string; mode: Mode } | null>(null);
  const modeRunningRef = useRef(false);
  const [sidebar, setSidebar] = useState(false);
  useEffect(() => {
    if (!sidebar) return;
    const desktop = window.matchMedia("(min-width: 781px)");
    const closeOnDesktop = () => { if (desktop.matches) setSidebar(false); };
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, [sidebar]);
  const [setupFromShot, setSetupFromShot] = useState(false);
  const boot = useQuery<Bootstrap>({
    queryKey: ["bootstrap", connection.token],
    queryFn: () => request("/api/bootstrap"),
    enabled: !!connection.token,
    refetchInterval: 7000,
  });
  const projectQuery = useQuery<Project>({
    queryKey: ["project", active, connection.token],
    queryFn: () => request("/api/projects/" + active),
    enabled: !!active && !!connection.token,
    refetchInterval: 5000,
  });
  const models = useQuery<Workflow[]>({
    queryKey: ["models", connection.token],
    queryFn: () => request("/api/workflows"),
    enabled: !!connection.token && featurePhase >= 2,
    staleTime: 10000,
  });
  const project = projectQuery.data;
  const data = boot.data;
  const connected = !!connection.token && !!data && !boot.isError;
  const shotWorkspace = data?.workspace_folder || (data ? connection.url : "practice:" + connection.url);
  const tutorialProgress = page === "Overview" ? getTutorialSummary() : null;
  const productions=useQuery<{id:string;title:string;purpose:string;episode_count:number}[]>({
    queryKey:["productions"],queryFn:()=>request("/api/productions"),enabled:connected,refetchInterval:10000
  });
  const shows=productions.data||[];
  const openShow=(id:string)=>{setProductionFocus(id);go("Overview");};
  const savedProjects = data?.projects.filter(p => !p.production_id) ?? [];
  const scene = project?.scenes.find((s) => s.id === selected);
  const jobs = data?.jobs || [];
  const activeJobs = jobs.filter((j) =>
    ["running", "submitted", "reconciling"].includes(j.status),
  );
  const pending = jobs.filter((j) =>
    ["queued", "waiting", "awaiting_review"].includes(j.status),
  );
  const notify = (text: string, tone: "success" | "warning" | "error" = "success") => {
    window.clearTimeout(toastTimer.current);
    setToast(text ? { text, tone } : null);
    if (text) toastTimer.current = window.setTimeout(() => setToast(null), 5500);
  };
  const refresh = async () => {
    await Promise.allSettled([
      cache.invalidateQueries({ queryKey: ["bootstrap"] }),
      cache.invalidateQueries({ queryKey: ["project"] }),
      cache.invalidateQueries({queryKey:["productions"]}),
      cache.invalidateQueries({ queryKey: ["models"] }),
    ]);
  };
  useCompletionNotifications(jobs, notify);
  async function act(fn: () => Promise<any>, success = "Saved") {
    if(actionBusy.current)return;
    problemOrigin.current=document.activeElement instanceof HTMLElement?document.activeElement:null;
    const session = useConnection.getState().token;
    if (!session || cache.getQueryState(["bootstrap", session])?.status === "error") {
      setProblem("Reconnect this browser to your local Studio before saving or starting a job.");
      return;
    }
    actionBusy.current=true;
    setBusy(true);
    setProblem("");
    try {
      const value = await fn();
      await refresh();
      if (success) notify(success);
      return value;
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      actionBusy.current=false;
      setBusy(false);
    }
  }
  const choose = (id: string, destination = lastProjectStep(id), target?: ActivityTarget) => {
    if (document.querySelector('[data-unprotected="true"]')) {
      setProblem(
        "Save or discard the current draft before leaving. This browser could not protect it.",
      );
      return;
    }
    writePreference("sceneflow.project", id);
    setSelected(target?.sceneId || "");
    setTaskTarget(target);
    setPage(destination,id);
  };
  function openRestored(restored: RestoredProject) {
    if (restored.restore_kind === "production") {
      void cache.invalidateQueries({ queryKey: ["productions"] });
      setProductionFocus(restored.id);
      go("Overview");
    } else if (restored.restore_kind === "guided_shot") {
      void cache.invalidateQueries({ queryKey: ["first-shot-check"] });
      setRestoredShot(restored.id);
      go(FIRST_SHOT_PAGE);
    } else {
      choose(restored.id);
    }
    void refresh();
    notify(`Opened ${restored.title}.`);
  }
  useEffect(() => {
    function receiveLink() {
      const code = consumeLaunchPairCode();
      if (code) {
        setLaunchCode(code);
        setPairOpen(true);
      }
    }
    window.addEventListener("hashchange", receiveLink);
    return () => window.removeEventListener("hashchange", receiveLink);
  }, []);
  function closePair() {
    afterPair.current = null;
    setLaunchCode("");
    setPairOpen(false);
  }
  function withStudio(action: () => void) {
    if (connected) action();
    else {
      afterPair.current = action;
      setPairOpen(true);
    }
  }
  const openNewProject = () => withStudio(() => setNewOpen(true));
  const openFirstShot = () => { setRestoredShot(""); go(FIRST_SHOT_PAGE); };
  function openPractice(selection: TutorialSelection) {
    withStudio(() => {
      void act(async () => {
        const { title, take, trim } = selection;
        const request_id = await practiceRequestId(useConnection.getState().url, selection);
        const practice = await request<Project>("/api/tutorial/project", { title, take, trim, request_id });
        practiceToShow.current = practice.id;
        choose(practice.id, "Timeline");
      }, "Opened your practice edit.");
    });
  }
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "k") {
        event.preventDefault();
        if (document.querySelector('[role="dialog"]:not(.command-modal)')) return;
        setSearchOpen((v) => !v);
      }
      if (event.key === "Escape") {
        closePair();
        setSearchOpen(false);
        setSidebar(false);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);
  useEffect(() => {
    if (!pairOpen && !newOpen && !searchOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
    if (!dialog) return;
    const firstField = dialog.querySelector<HTMLElement>("[data-dialog-start]") ||
      dialog.querySelector<HTMLElement>("input,textarea,button");
    firstField?.focus();
    const trap = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const items = Array.from(
        dialog.querySelectorAll<HTMLElement>(
          "button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),summary,a[href]",
        ),
      ).filter((el) => el.getClientRects().length);
      if (!items.length) return;
      if (e.shiftKey && document.activeElement === items[0]) {
        e.preventDefault();
        items[items.length - 1].focus();
      } else if (
        !e.shiftKey &&
        document.activeElement === items[items.length - 1]
      ) {
        e.preventDefault();
        items[0].focus();
      }
    };
    document.addEventListener("keydown", trap);
    return () => {
      document.removeEventListener("keydown", trap);
      if (previous?.isConnected) previous.focus();
    };
  }, [pairOpen, newOpen, searchOpen]);
  useEffect(() => {
    if (!connection.token) return;
    let socket: WebSocket | undefined;
    let stopped = false;
    let timer: number;
    const open = async () => {
      try {
        const { ticket } = await request("/api/events/ticket", {});
        if (stopped) return;
        socket = new WebSocket(
          connection.url.replace("http:", "ws:") +
            "/ws?ticket=" +
            encodeURIComponent(ticket),
        );
        socket.onmessage = (event) => {
          const value = JSON.parse(event.data);
          if (value.kind !== "heartbeat") refresh();
        };
        socket.onclose = () => {
          if (!stopped) timer = window.setTimeout(open, 4000);
        };
      } catch {
        if (!stopped) timer = window.setTimeout(open, 8000);
      }
    };
    open();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, [connection.token, connection.url]);
  async function launchAutopilotStart(
    projectId: string,
    payload: { model?: string; scene_count?: number } = {},
  ) {
    setAutopilotLaunchingId(projectId);
    try {
      await request(`/api/projects/${projectId}/autopilot/start`, {
        ...payload,
        auto_prepare: true,
      });
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["performance", projectId] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness", projectId] }),
        cache.invalidateQueries({ queryKey: ["models"] }),
        refresh(),
      ]);
      notify("Autopilot started. Continuing through finished MP4 export.");
    } catch (startErr) {
      const detail = (startErr as Error).message;
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["performance", projectId] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness", projectId] }),
        refresh(),
      ]);
      setProblem("Autopilot setup needs attention before starting: " + detail);
      notify("Autopilot mode active. Finish the setup below to start.", "warning");
    } finally {
      setAutopilotLaunchingId((current) => (current === projectId ? "" : current));
    }
  }
  async function quickAutopilot(brief: string, shape: string, length: number, references?: File[]) {
    const defaults = cache.getQueryData<any>(["model-defaults"]);
    return newProject(titleFromBrief(brief), brief, false, {
      purpose: "short",
      title: titleFromBrief(brief),
      brief,
      length,
      shape,
      mode: "automatic",
      model: "auto",
      plan: true,
      chain_style_reference: defaults?.settings?.default_chain_style_reference ?? !!defaults?.reference_workflow_ready,
      auto_audio: defaults?.settings?.default_auto_audio ?? true,
      auto_captions: defaults?.settings?.default_auto_captions ?? true,
      audio_style: defaults?.settings?.default_audio_style ?? "dialogue",
      references,
    });
  }
  async function newProject(
    title: string,
    brief: string,
    example = false,
    options?: NewVideoOptions,
  ) {
    if(options?.purpose && options.purpose!=='short'){
      return act(async()=>{const p=await request('/api/productions',{request_id:options.request_id,title,brief,purpose:options.purpose});setProductionFocus(p.id);if(options.purpose==='music_video'&&p.episodes[0]?.sequences[0]){choose(p.episodes[0].sequences[0].project_id,'Timeline');}else go('Overview');return p;},'Production created. Plan it before making footage.');
    }
    let requestId = options?.request_id;
    if (example) {
      const storageKey = "sceneflow.starter.halloween." + (data?.workspace_folder || connection.url);
      if (starterAttempt.current?.storageKey !== storageKey) {
        const saved = readPreference(storageKey);
        const id = saved && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(saved) ? saved : crypto.randomUUID();
        starterAttempt.current = { storageKey, id };
        writePreference(storageKey, id);
      }
      requestId = starterAttempt.current.id;
    }
    const created = await act(
      async () => {
        let p = await request<Project>("/api/projects", {
          request_id: requestId,
          starter: example ? "springfield_halloween" : undefined,
          title,
          brief,
          mode: options?.mode || "hybrid",
          settings: options
            ? {
                llm: options.model || "auto",
                video_shape: options.shape,
                target_seconds: options.length,
                scene_count: sceneCountForTarget(options.length),
                width:
                  options.shape === "portrait"
                    ? 256
                    : options.shape === "square"
                      ? 384
                      : 640,
                height:
                  options.shape === "portrait"
                    ? 448
                    : options.shape === "square"
                      ? 384
                      : 352,
                image_steps: 20,
                ...(options.chain_style_reference !== undefined ? { chain_style_reference: options.chain_style_reference } : {}),
                ...(options.auto_audio !== undefined ? { auto_audio: options.auto_audio } : {}),
                ...(options.auto_captions !== undefined ? { auto_captions: options.auto_captions } : {}),
                ...(options.audio_style ? { audio_style: options.audio_style } : {}),
              }
            : {},
        });
        let destination: string | undefined;
        let asyncAutopilotPayload: { model: string; scene_count: number } | null = null;
        try {
          if (options) {
            const refFiles = options.references?.length ? options.references : options.reference ? [options.reference] : [];
            if (refFiles.length) {
              const refIds: string[] = [];
              for (const file of refFiles.slice(0, 3)) {
                const imported = await upload(
                  `/api/projects/${p.id}/references/import`,
                  file,
                );
                refIds.push(imported.asset_id);
              }
              p = await request(
                `/api/projects/${p.id}`,
                {
                  revision: p.revision,
                  settings: { reference_asset_ids: refIds },
                },
                "PATCH",
              );
            }
            if (options.plan && (options.model || "auto") && brief.trim()) {
              if (options.mode === "automatic") {
                destination = "Storyboard";
                asyncAutopilotPayload = {
                  model: options.model || "auto",
                  scene_count: sceneCountForTarget(options.length),
                };
              } else {
                await request(`/api/projects/${p.id}/plan`, {
                  model: options.model || "auto",
                  scene_count: sceneCountForTarget(options.length),
                  auto_apply: false,
                  auto_continue: false,
                });
                destination = "AI Director";
              }
            } else if (options.mode === "automatic") {
              destination = "Storyboard";
            }
          }
        } catch (error) {
          notify(
            "Your video was created. Setup needs attention: " +
              (error as Error).message,
            "warning",
          );
        }
        choose(p.id, destination);
        if (asyncAutopilotPayload) {
          void launchAutopilotStart(p.id, asyncAutopilotPayload);
        }

        return p;
      },
      options ? "" : "Project created",
    );
    if (created && example && starterAttempt.current) {
      writePreference(starterAttempt.current.storageKey, null);
      starterAttempt.current = null;
    }
    return created;
  }
  async function modeChange(mode: Mode) {
    if (!project) return;
    const projectId = project.id;
    modeTargetRef.current = { id: projectId, mode };
    setProblem("");
    cache.setQueryData<Project>(["project", projectId, connection.token], (old) =>
      old ? { ...old, mode } : old,
    );
    if (modeRunningRef.current) return;
    modeRunningRef.current = true;
    try {
      let lastMode = mode;
      let latestRevision = project.revision;
      let latestUpdated: Project | undefined;
      while (modeTargetRef.current && modeTargetRef.current.id === projectId) {
        const targetMode = modeTargetRef.current.mode;
        modeTargetRef.current = null;
        lastMode = targetMode;
        const fresh = cache.getQueryData<Project>(["project", projectId, connection.token]);
        if (fresh?.revision && fresh.revision > latestRevision) {
          latestRevision = fresh.revision;
        }
        const updated = await request<Project>(
          "/api/projects/" + projectId,
          { revision: latestRevision, mode: targetMode },
          "PATCH",
        );
        latestRevision = updated.revision;
        latestUpdated = updated;
        const queuedNext = modeTargetRef.current as { id: string; mode: Mode } | null;
        const newerPending =
          queuedNext && queuedNext.id === projectId
            ? queuedNext.mode
            : null;
        cache.setQueryData<Project>(
          ["project", projectId, connection.token],
          newerPending ? { ...updated, mode: newerPending } : updated,
        );
      }
      await Promise.allSettled([
        cache.invalidateQueries({ queryKey: ["performance", projectId] }),
        cache.invalidateQueries({ queryKey: ["autopilot-readiness", projectId] }),
        cache.invalidateQueries({ queryKey: ["bootstrap"] }),
      ]);
      const hasBusyJobs = jobs.some(
        (j) =>
          j.project_id === projectId &&
          ["queued", "running", "submitted", "reconciling"].includes(j.status),
      );
      const needsWork =
        !!latestUpdated &&
        (!latestUpdated.scenes.length
          ? !!latestUpdated.brief.trim()
          : latestUpdated.scenes.some(
              (s) =>
                !s.body?.disabled &&
                (!s.selected_video_id || s.video_current === false || !s.selected_image_id || s.image_current === false),
            ) || !latestUpdated.timeline?.clips?.length);
      if (lastMode === "automatic" && !hasBusyJobs && needsWork) {
        void launchAutopilotStart(projectId);
      } else {
        notify(
          lastMode === "manual"
            ? "Manual mode: active work can finish; new automatic jobs will wait."
            : lastMode === "automatic"
              ? "Autopilot mode active."
              : "Production mode updated. Completed assets are preserved.",
        );
      }
    } catch (e) {
      await refresh();
      setProblem((e as Error).message);
    } finally {
      modeRunningRef.current = false;
    }
  }
  function addScene(){
    if(!project)return;
    return act(async()=>{
      const s=await request(`/api/projects/${project.id}/scenes`,{title:`Scene ${project.scenes.length+1}`,body:{}});
      if(page!=="Storyboard")go("Storyboard");
      setTaskTarget(undefined);setSelected(s.id);
    },"Scene added.");
  }
  async function produce(scope: string) {
    if (!project) return;
    if (scope === "all" && !project.scenes.length) {
      if (project.mode === "automatic") {
        await act(
          () => request(`/api/projects/${project.id}/autopilot/start`, { auto_prepare: true }),
          "Autopilot started. Follow progress in Activity.",
        );
        return;
      }
      if (!project.settings.llm || project.mode === "manual") {
        setPage("AI Director");
        notify(
          "Add scenes manually, or choose a local planning model to develop the brief.",
        );
        return;
      }
      await act(
        () =>
          request(`/api/projects/${project.id}/plan`, {
            model: project.settings.llm || "auto",
            scene_count: project.settings.scene_count || 4,
            auto_apply: false,
            auto_continue: false,
          }),
        "Planning queued. Assisted mode presents a proposal for review.",
      );
      return;
    }
    await act(
      () =>
        request(`/api/projects/${project.id}/produce`, {
          scope,
          scene_id: selected || null,
        }),
      scope === "all"
        ? "Production planned from your existing valid assets."
        : "Jobs added to the production queue.",
    );
  }
  useEffect(() => {
    if (taskTarget?.sceneId && ["Storyboard", "Image Studio", "Video Studio"].includes(page)) return;
    window.scrollTo(0, 0);
    const heading = document.querySelector<HTMLElement>("main h1, main h2");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }, [page, active]);
  useEffect(() => {
    if (scene && taskTarget?.sceneId !== scene.id && ["Storyboard", "Image Studio", "Video Studio"].includes(page))
      requestAnimationFrame(() =>
        document
          .querySelector(".scene-editor")
          ?.scrollIntoView({ block: "start" }),
      );
  }, [scene?.id, page, taskTarget]);
  const go = (next: string, returnToShot = false) => {
    if (document.querySelector('[data-unprotected="true"]')) {
      setProblem(
        "Save or discard the current draft before leaving. This browser could not protect it.",
      );
      return;
    }
    setSetupFromShot(next === "Setup" && returnToShot);
    setTaskTarget(undefined);
    setPage(next);
    setSidebar(false);
  };
  const dismissNavigation = () => {
    setSidebar(false);
    requestAnimationFrame(() => document.getElementById("studio-menu-toggle")?.focus());
  };
  return (
    <div
      className={
        "app-shell" +
        (scene && ["Storyboard", "Image Studio", "Video Studio"].includes(page)
          ? " scene-open"
          : "")
      }
    >
      {sidebar && <button type="button" tabIndex={-1} aria-label="Dismiss navigation" className="studio-scrim" onClick={dismissNavigation} />}
      <aside id="studio-navigation" aria-label="Studio navigation" className={`sidebar ${sidebar ? "open" : ""}`}
        onKeyDown={event => { if (sidebar && event.key === "Escape") dismissNavigation(); }}>
        {sidebar && <button type="button" autoFocus className="studio-drawer-close" aria-label="Close navigation" onClick={dismissNavigation}><X size={18} /></button>}
        <a
          className="brand"
          href="#"
          onClick={(e) => {
            e.preventDefault();
            go("Overview");
          }}
        >
          <span className="brand-mark">
            <Clapperboard size={22} />
          </span>
          <span>
            SceneFlow<span className="brand-sub">AI STUDIO</span>
          </span>
        </a>
        <button
          className="button primary sidebar-create"
          onClick={() => { setSidebar(false); openNewProject(); }}
        >
          <Plus size={16} aria-hidden="true" /> New production
        </button>
        <nav>
          {["workspace", "production", "studio"]
            .filter((group) => NAV.some((n) => n[2] === group))
            .map((group) => (
              <React.Fragment key={group}>
                <div className="nav-label">{group}</div>
                {NAV.filter((n) => n[2] === group).map(([label, Icon]) => (
                  <button
                    key={label}
                    onClick={() => go(label)}
                    className={`nav-item ${page === label ? "active" : ""}`}
                    aria-current={page === label ? "page" : undefined}
                  >
                    <Icon size={18} />
                    <span>{PAGE_NAMES[label] || label}</span>
                    {label === "Generation Queue" && pending.length > 0 && (
                      <small>{pending.length}</small>
                    )}
                  </button>
                ))}
              </React.Fragment>
            ))}
        </nav>
        <div className="sidebar-bottom">
          <button className="agent-button" onClick={() => { setSidebar(false); if (connected) go("Settings"); else setPairOpen(true); }}>
            <span className={`status-dot ${connected ? "online" : ""}`} />
            <span>
              {connected ? "Connected to this PC" : boot.isError ? "Reconnect to Studio" : "Connect this browser"}
            </span>
            <Link2 size={14} />
          </button>
          <span className="release-label">{phase}</span>
        </div>
      </aside>
      <div className="main-shell" inert={sidebar || undefined}>
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-menu"
              id="studio-menu-toggle"
              aria-controls="studio-navigation" aria-expanded={sidebar}
              onClick={() => setSidebar(!sidebar)}
              aria-label={sidebar?'Close navigation':'Open navigation'}
            >
              <Menu size={20} />
            </button>
            <span>Workspace</span>
            <ChevronRight size={14} />
            <strong>{PAGE_NAMES[page] || page}</strong>
          </div>
          <div className="top-actions">
            <button
              className="search-button"
              aria-label="Search projects and tools"
              onClick={() => setSearchOpen(true)}
            >
              <Search size={15} />
              <span>Search projects and tools</span>
              <kbd>Ctrl K</kbd>
            </button>
            <button
              className="avatar"
              onClick={() => go("Settings")}
              aria-label="Studio settings"
            >
              <SettingsIcon size={16} aria-hidden="true" />
            </button>
          </div>
        </header>
        <main>
          {problem && <ActionProblem message={problem} origin={problemOrigin.current} dismiss={()=>setProblem("")} help={()=>go("Help")}/>}
          <div key={page === TUTORIAL_PAGE ? page : page + (!project ? "" : active)}>
              {page !== TUTORIAL_PAGE && (!connection.token || boot.isError) && (
                <div className="connection-banner">
                  <Link2 size={17} />
                  <span>
                    {boot.isError
                      ? "Open the installed SceneFlow app again to reconnect to your saved work."
                      : "Open the installed SceneFlow app on this PC to save projects. You can try the tutorial here."}
                  </span>
                  <button onClick={() => setPairOpen(true)}>
                    Connect <ArrowRight size={14} />
                  </button>
                </div>
              )}
              {page === TUTORIAL_PAGE ? (
                <StudioTutorial onClose={closeTutorial} onCreate={openNewProject} onOpenPractice={openPractice} busy={busy} />
              ) : connection.token && boot.isPending ? (
                <section className="panel" role="status">
                  <h2>Reconnecting your local studio…</h2>
                  <p>Loading saved productions and current jobs.</p>
                </section>
              ) : page === "Overview" ? (
                <>
                  <StudioHome returning={!!savedProjects.length||!!shows.length} progress={tutorialProgress!}
                    onTutorial={() => go(TUTORIAL_PAGE)} onCreate={openNewProject} onShot={openFirstShot}
                    onSetup={() => go("Setup")}
                    setupWarning={
                      data && (!data.settings.setup_complete || !data.services.comfy.connected || !data.services.ollama.connected || !data.services.ollama.models?.length)
                        ? !data.services.comfy.connected
                          ? "ComfyUI setup needed"
                          : !data.services.ollama.connected || !data.services.ollama.models?.length
                            ? "Planner model setup needed"
                            : "Finish folder setup"
                        : undefined
                    }
                    onQuickAutopilot={(brief, shape, length, references) =>
                      connected
                        ? quickAutopilot(brief, shape, length, references)
                        : withStudio(() => void quickAutopilot(brief, shape, length, references))
                    }
                    quickDisabled={!connected}
                    quickBusy={busy || !!autopilotLaunchingId}>
                  {data && <section className="home-library" aria-labelledby="saved-projects-heading">
                    <div className="home-library-head">
                      <h2 id="saved-projects-heading">Saved projects <span>{savedProjects.length+shows.length}</span></h2>
                      <RestoreProject onRestored={openRestored} disabled={busy || !connected} />
                    </div>
                    {!connected && <p>Showing your last project list. Reconnect to open or restore a project.</p>}
                    {savedProjects.length+shows.length > 0 ? (
                      <div className="project-grid">
                        {shows.map(p=><button key={"show-"+p.id} className="project-card" disabled={!connected} onClick={()=>openShow(p.id)}>
                          <div className="project-cover" aria-hidden="true"><Clapperboard size={24}/></div>
                          <div className="project-card-info"><h3>{p.title}</h3><span>{p.purpose==="series"?"Show":p.purpose==="music_video"?"Music video":"Movie"}</span></div>
                          <ChevronRight className="project-arrow" size={15} aria-hidden="true"/>
                        </button>)}
                        {savedProjects.map(p => {
                          const cover = data.assets.find(a => a.project_id === p.id && a.kind === "image");
                          return (
                            <button key={p.id} className="project-card" disabled={!connected} onClick={() => {
                              if (p.guided_shot) { setRestoredShot(p.id); go(FIRST_SHOT_PAGE); }
                              else choose(p.id);
                            }}>
                              <div className="project-cover" aria-hidden="true">
                                {cover ? <Media asset={cover} /> : <Clapperboard size={24} />}
                              </div>
                              <div className="project-card-info">
                                <h3>{p.title}</h3>
                                <span>{p.scene_count ?? 0} {p.scene_count === 1 ? "scene" : "scenes"} · {MODES.find(m => m.id === p.mode)?.name || p.mode}</span>
                                <span>{p.guided_shot ? "Open shot guide · " : ""}Edited {new Date(p.updated * 1000).toLocaleDateString()}</span>
                              </div>
                              <ChevronRight className="project-arrow" size={15} aria-hidden="true" />
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="new-project-area">
                        <p>Your editable projects will appear here. You can also open a backup from another Studio.</p>
                        <details><summary>More starter options</summary><div className="starter-card">
                          <Clapperboard size={20} aria-hidden="true" />
                          <h4>Start with a Halloween storyboard</h4>
                          <p>
                            Open an eight-scene Halloween storyboard, ready for
                            your own direction.
                          </p>
                          <button
                            disabled={!connected || busy}
                            onClick={() =>
                              newProject(
                                "A Springfield Halloween",
                                "An eight-scene cartoon Halloween window projection. Preserve recognizable characters, dark backgrounds, subtle readable motion and a looping atmosphere.",
                                true,
                              )
                            }
                          >
                            Use Halloween starter <ArrowRight size={15} />
                          </button>
                        </div></details>
                      </div>
                    )}
                  </section>}
                  {data && <ProductionsHub connected={connected} act={act} choose={choose} models={data.services.ollama.models.filter((m:any)=>!m.remote_host)} focusId={productionFocus} onFocusHandled={() => setProductionFocus('')} onRestored={openRestored}/>}
                  </StudioHome>
                  {data && !data.settings.setup_complete && <section className="panel setup-welcome">
                    <h2>Choose where new files go</h2>
                    <p>Select a drive for footage, model downloads and finished videos.</p>
                    <Button onClick={() => go("Setup")}>Choose folders</Button>
                  </section>}
                  {data?.settings.setup_complete && <details className="home-tools">
                    <summary>Folders and storage</summary>
                    {data.workspace_folder && <p>This Studio saves projects in <strong>{data.workspace_folder}</strong>.</p>}
                    <Button onClick={() => go("Setup")}>View folders and optional tools</Button>
                  </details>}
                  {connected && data && <ReadinessCoach onSettings={() => go("Settings")} onModels={() => go("Model Library")}>
                    <section className="studio-status" aria-label="Computer status">
                    <div className="status-grid">
                      <ServiceCard
                        icon={Clapperboard}
                        title="ComfyUI"
                        status={
                          data?.services.comfy.connected
                            ? "Ready to connect workflows"
                            : "Not connected"
                        }
                        detail={
                          data?.services.comfy.version
                            ? `Version ${data.services.comfy.version}`
                            : "Your image & video engine"
                        }
                        good={!!data?.services.comfy.connected}
                      />
                      <ServiceCard
                        icon={Sparkles}
                        title="Ollama"
                        status={
                          data?.services.ollama.connected
                            ? `${data.services.ollama.models.length} models installed`
                            : "Optional · not connected"
                        }
                        detail="Your local creative partner"
                        good={!!data?.services.ollama.connected}
                      />
                      <div className="status-card">
                        <div className="status-card-top">
                          <Zap size={19} />
                          <span>GPU memory</span>
                        </div>
                        <strong>
                          {data?.resources.gpu
                            ? `${fmt(data.resources.gpu.used)} / ${fmt(data.resources.gpu.total)}`
                            : "Unavailable"}
                        </strong>
                        <div className="meter">
                          <span
                            style={{
                              width: data?.resources.gpu
                                ? `${(data.resources.gpu.used / data.resources.gpu.total) * 100}%`
                                : "0%",
                            }}
                          />
                        </div>
                        <small>
                          {data?.resources.gpu?.name ||
                            "Graphics card information unavailable"}
                        </small>
                      </div>
                      <div className="status-card">
                        <div className="status-card-top">
                          <Folder size={19} />
                          <span>Project storage</span>
                        </div>
                        <strong>
                          {data
                            ? `${fmt(data.resources.disk_free)} available`
                            : "Stored on your computer"}
                        </strong>
                        <small>Projects, media, and exports stay local.</small>
                      </div>
                    </div>
                    </section>
                  </ReadinessCoach>}
                </>
              ) : page === FIRST_SHOT_PAGE ? (
                <FirstShot key={shotWorkspace + restoredShot} initialProjectId={restoredShot}
                  workspace={shotWorkspace} connected={connected} onConnect={() => setPairOpen(true)}
                  onHome={() => go("Overview")} onSetup={() => go("Setup", true)} onTutorial={() => go(TUTORIAL_PAGE)}
                  onEdit={id => { choose(id, "Timeline"); void refresh(); }}
                  media={(id, kind, label) => <Media key={id} asset={{ id, kind }} controls={kind === "video"} label={label}/>}
                />
              ) : page === "Help" ? (
                <HelpPage go={go} openShot={openFirstShot} />
              ) : page === "Generation Queue" ? (
                <ActivityPage
                  projects={data?.projects || []}
                  jobs={jobs}
                  act={act}
                  openTask={(id, target) => {
                    if (target.page === "Overview") {
                      setProductionFocus(target.productionId || "");
                      go("Overview");
                    } else if (target.page === "Setup") go("Setup");
                    else choose(id, target.page, target);
                  }}
                />
              ) : page === "Setup" ? (
                connected ? <StudioSetup act={act} done={() => go(setupFromShot ? FIRST_SHOT_PAGE : "Overview")} returnToShot={setupFromShot} onFirstShot={openFirstShot} /> : <Empty title="Connect your studio first" description="Start SceneFlow on this PC, then connect this browser." action={<Button primary onClick={() => setPairOpen(true)}>Connect</Button>} />
              ) : page === "Settings" ? (
                <FriendlySettings
                  project={project}
                  data={data}
                  act={act}
                  go={go}
                  onPair={() => setPairOpen(true)}
                />
              ) : page === "Model Library" ? (
                <ModelsPage
                  workflows={models.data || []}
                  data={data}
                  act={act}
                  refresh={refresh}
                />
              ) : active && connected && projectQuery.isLoading ? (
                <section className="panel" role="status">Opening your saved project…</section>
              ) : !project ? (
                <Empty
                  title="Choose a production"
                  description="Open a project from your workspace, or start a fresh story."
                  action={
                    <Button primary onClick={() => go("Overview")}>
                      <Folder size={16} />
                      Go to workspace
                    </Button>
                  }
                />
              ) : (
                <>
                  <div className="production-heading">
                    <div>
                      <button
                        className="back-link"
                        onClick={() => go("Overview")}
                      >
                        <ArrowLeft size={14} />
                        My productions
                      </button>
                      <h1>{project.title}</h1>
                      <p className="project-brief-summary">
                        {project.brief ||
                          "Your next story, one scene at a time."}
                      </p>
                    </div>
                    <div
                      className="mode-switch"
                      role="group"
                      aria-label="Production mode"
                    >
                      {MODES.map((m) => (
                        <button
                          title={m.description}
                          key={m.id}
                          className={project.mode === m.id ? "selected" : ""}
                          aria-pressed={project.mode === m.id}
                          onClick={() => modeChange(m.id)}
                        >
                          {m.id === "automatic" ? (
                            <Sparkles size={13} />
                          ) : m.id === "hybrid" ? (
                            <WandSparkles size={13} />
                          ) : (
                            <SlidersHorizontal size={13} />
                          )}{" "}
                          {m.name}
                        </button>
                      ))}
                    </div>
                  </div>
                  <ProjectStatus
                    project={project}
                    jobs={jobs}
                    act={act}
                    preparing={autopilotLaunchingId === project.id}
                    page={page}
                    go={go}
                    busy={busy}
                    canPlan={!!data?.services.ollama.connected && data.services.ollama.models.some(m=>!m.remote_host)}
                    openScene={(sceneId, targetPage, assetId) => {
                      choose(project.id, targetPage, {
                        page: targetPage,
                        label: "Review scene",
                        sceneId,
                        assetId,
                      });
                    }}
                    exportPreview={(() => {
                      if (project.mode !== "automatic" || !data?.assets?.length) return undefined;
                      const latestExport = data.assets
                        .filter(
                          (a: any) =>
                            a.project_id === project.id &&
                            a.kind === "export" &&
                            !a.metadata?.is_editing_preview &&
                            (!a.metadata?.timeline_revision ||
                              a.metadata.timeline_revision === project.timeline?.revision),
                        )
                        .sort((a: any, b: any) => (b.created || 0) - (a.created || 0))[0];
                      if (!latestExport) return undefined;
                      return (
                        <div className="autopilot-export-hero">
                          <Media asset={latestExport} controls />
                          <div className="button-row">
                            <button
                              type="button"
                              className="button primary"
                              disabled={busy}
                              onClick={() =>
                                act(async () => {
                                  const r = await request(`/api/assets/${latestExport.id}/download-ticket`, {});
                                  const link = document.createElement("a");
                                  link.href = connection.url + r.url;
                                  link.referrerPolicy = "no-referrer";
                                  document.body.append(link);
                                  link.click();
                                  link.remove();
                                }, "Download requested.")
                              }
                            >
                              Download MP4
                            </button>
                            <button
                              type="button"
                              className="button"
                              disabled={busy}
                              onClick={() =>
                                act(
                                  () => request(`/api/assets/${latestExport.id}/reveal`, {}),
                                  "Opened the saved video in its folder.",
                                )
                              }
                            >
                              Show in folder
                            </button>
                            <button
                              type="button"
                              className="button"
                              disabled={busy}
                              onClick={() =>
                                act(async () => {
                                  const cloned = await request<Project & { autopilot?: { started?: boolean; error?: string } }>(
                                    `/api/projects/${project.id}/duplicate`,
                                    { mode: "automatic", start_autopilot: true },
                                  );
                                  await refresh();
                                  choose(cloned.id, "Storyboard");
                                  return cloned;
                                }, "Started a fresh variation in Autopilot.")
                              }
                            >
                              Make another like this
                            </button>
                          </div>
                        </div>
                      );
                    })()}
                  />
                  <ProductionNavigator projectId={project.id} choose={choose}/>
                  <ProjectSteps project={project} page={page} go={go} />
                  {page === "Timeline" && (
                    <div className="primary-edit" ref={(panel) => {
                      if (!panel || practiceToShow.current !== project.id) return;
                      practiceToShow.current = "";
                      requestAnimationFrame(() => {
                        const heading = panel.querySelector("h2");
                        if (!panel.isConnected || !heading) return;
                        heading.tabIndex = -1;
                        heading.focus({ preventScroll: true });
                        panel.scrollIntoView({ block: "start" });
                      });
                    }}>
                      <TimelineEditor previewSeek={previewSeek} key={project.id} project={project} act={act} renderMedia={(a) => <Media asset={a} controls />} />
                    </div>
                  )}
                  <NextStep
                    project={project}
                    jobs={jobs}
                    canPlan={!!data?.services.ollama.connected && data.services.ollama.models.some(m=>!m.remote_host)}
                    addScene={addScene}
                    openScene={(sceneId, targetPage, assetId) => {
                      choose(project.id, targetPage, {
                        page: targetPage,
                        label: "Review scene",
                        sceneId,
                        assetId,
                      });
                    }}
                    page={page}
                    go={go}
                    act={act}
                    busy={busy}
                    preparing={autopilotLaunchingId === project.id}
                  />
                  {page === "Storyboard" && (
                    <StoryGuide project={project} go={go} act={act} />
                  )}
                  {['Storyboard','Timeline'].includes(page) && <SoundStudio key={project.id} project={project} act={act} storyServiceConnected={!!data?.services.ollama.connected} renderMedia={(a)=><Media asset={a}/>} goSetup={()=>go('Setup')}/>}
                  {page === "Image Studio" && (
                    <VisualBible
                      key={project.id}
                      project={project}
                      act={act}
                      renderMedia={(a) => <Media asset={a} />}
                    />
                  )}
                  <details className="project-advanced">
                    <summary>Video settings & advanced controls</summary>
                    <p>
                      {MODES.find((m) => m.id === project.mode)?.description}{" "}
                      Sound can be added in Edit. AI quality checking is{" "}
                      {project.settings.qa_enabled ? "on" : "off"}.
                    </p>
                    <ProductionSettings
                      storyServiceConnected={!!data?.services.ollama.connected}
                      key={project.id}
                      project={project}
                      workflows={models.data || []}
                      models={data?.services.ollama.models || []}
                      act={act}
                    />
                    <ProductionInsights project={project} />
                    <BackupPanel project={project} act={act} onRestored={openRestored} />
                  </details>
                  {["Storyboard", "Image Studio", "Video Studio"].includes(
                    page,
                  ) ? (
                    <div
                      className={`story-workspace ${scene ? "with-inspector" : ""}`}
                    >
                      <section>
                        <div className="section-heading compact">
                          <div>
                            <h2>
                              {scene
                                ? "Scenes"
                                : page === "Storyboard"
                                  ? "Your scenes"
                                  : PAGE_NAMES[page]}
                            </h2>
                            <p>
                              {page === "Storyboard"
                                ? "Shape the story. Refine every frame."
                                : page === "Image Studio"
                                  ? "Create or choose a starting photo for each scene."
                                  : "Animate your chosen starting photos into moving clips."}
                            </p>
                          </div>
                          <Button onClick={addScene} disabled={busy}>
                            <Plus size={15} />
                            Add scene
                          </Button>
                        </div>
                        {project.scenes.length ? (
                          <div className="scene-grid">
                            {project.scenes.map((s, index) => {
                              const image =
                                s.assets.find(
                                  (a) => a.id === s.selected_image_id,
                                ) || s.assets.find((a) => a.kind === "image");
                              const video = s.assets.find(
                                (a) => a.id === s.selected_video_id,
                              );
                              const activeJob = jobs.find(
                                (j) =>
                                  j.scene_id === s.id &&
                                  ["queued", "running", "submitted", "reconciling"].includes(j.status),
                              );
                              const job =
                                activeJob ||
                                jobs.find(
                                  (j) =>
                                    j.scene_id === s.id &&
                                    !["superseded", "cancelled"].includes(
                                      j.status,
                                    ),
                                );
                              const liveJobLabel = activeJob
                                ? `${activeJob.kind === "image" ? "Photo" : activeJob.kind === "video" ? "Clip" : activeJob.kind === "qa" ? "QA" : "Task"} ${
                                    activeJob.status === "queued"
                                      ? "queued"
                                      : activeJob.progress > 0
                                        ? `${Math.round(activeJob.progress * 100)}%`
                                        : short(activeJob.status).toLowerCase()
                                  }`
                                : null;
                              const activePct =
                                activeJob && activeJob.status !== "queued"
                                  ? Math.min(100, Math.max(4, Math.round((activeJob.progress || 0) * 100)))
                                  : 0;
                              return (
                                <article
                                  className={`scene-card ${selected === s.id ? "selected" : ""}`}
                                  key={s.id}
                                >
                                  <button
                                    type="button"
                                    className="scene-card-select"
                                    onClick={() => { setTaskTarget(undefined); setSelected(s.id); }}
                                  >
                                    <div className="scene-poster">
                                      {page === "Video Studio" && video ? (
                                        <Media asset={video} />
                                      ) : image ? (
                                        <Media asset={image} />
                                      ) : (
                                        <div
                                          className={`scene-sketch sketch-${index % 4}`}
                                        >
                                          <span>
                                            SCENE{" "}
                                            {String(index + 1).padStart(2, "0")}
                                          </span>
                                          <Clapperboard size={31} />
                                          <div className="sketch-orb" />
                                        </div>
                                      )}
                                      <span className="scene-number">
                                        {String(index + 1).padStart(2, "0")}
                                      </span>
                                      <span className="scene-duration">
                                        <Clock size={11} />
                                        {s.body.duration || 3}s
                                      </span>
                                      <div className="scene-overlay">
                                        <span>
                                          <Edit3 size={14} />
                                          Direct scene
                                        </span>
                                      </div>
                                      {activeJob && (
                                        <div className="scene-progress-track" aria-hidden="true">
                                          <div
                                            className={"scene-progress-fill" + (activeJob.status === "queued" ? " queued" : "")}
                                            style={{ width: activeJob.status === "queued" ? "100%" : `${activePct}%` }}
                                          />
                                        </div>
                                      )}
                                    </div>
                                    <div className="scene-card-body">
                                      <div className="scene-title-row">
                                        <h3>{s.title}</h3>
                                        <ChevronRight size={17} />
                                      </div>
                                      <p>
                                        {s.body.summary ||
                                          "A new scene, waiting for your direction."}
                                      </p>
                                      <div className="scene-card-footer">
                                        <Badge
                                          tone={
                                            activeJob
                                              ? "cyan"
                                              : video
                                                ? "green"
                                                : image
                                                  ? "cyan"
                                                  : job?.status === "failed"
                                                    ? "red"
                                                    : ""
                                          }
                                        >
                                          {liveJobLabel
                                            ? liveJobLabel
                                            : s.body.disabled
                                              ? "Excluded"
                                              : video
                                                ? s.selected_video_id &&
                                                  s.video_current === false
                                                  ? "Clip needs updating"
                                                  : video.approved
                                                    ? "Clip ready"
                                                    : "Review clip"
                                                : image
                                                  ? s.selected_image_id &&
                                                    s.image_current === false
                                                    ? "Photo needs updating"
                                                    : image.approved
                                                      ? "Photo ready"
                                                      : "Choose a photo"
                                                  : job
                                                    ? short(job.status)
                                                    : "Not started"}
                                        </Badge>
                                        <span>
                                          {
                                            s.assets.filter(
                                              (a) => a.kind === "image",
                                            ).length
                                          }{" "}
                                          photos ·{" "}
                                          {
                                            s.assets.filter(
                                              (a) => a.kind === "video",
                                            ).length
                                          }{" "}
                                          clips
                                        </span>
                                      </div>
                                    </div>
                                  </button>
                                  <div className="scene-card-actions">
                                    <button
                                      type="button"
                                      disabled={busy}
                                      onClick={() =>
                                        act(
                                          () =>
                                            request(`/api/scenes/${s.id}`, {
                                              revision: s.revision,
                                              body: { ...s.body, disabled: !s.body.disabled },
                                            }, "PATCH"),
                                          s.body.disabled ? `${s.title} included in video.` : `${s.title} excluded from video.`,
                                        )
                                      }
                                    >
                                      {s.body.disabled ? "Include" : "Exclude"}
                                    </button>
                                    {!activeJob && !s.body.disabled && (
                                      <button
                                        type="button"
                                        disabled={busy}
                                        onClick={() =>
                                          act(
                                            () => request(`/api/scenes/${s.id}/reroll`, {}),
                                            project.mode === "automatic"
                                              ? `Re-rolling ${s.title} and updating MP4 automatically.`
                                              : `Re-rolling photo for ${s.title}.`,
                                          )
                                        }
                                      >
                                        Re-roll
                                      </button>
                                    )}
                                    {!activeJob && job?.status === "failed" && (
                                      <button
                                        type="button"
                                        disabled={busy}
                                        onClick={() =>
                                          act(
                                            () =>
                                              request(
                                                `/api/jobs/${job.id}/retry`,
                                                project.mode === "automatic" ? { continue_autopilot: true } : {},
                                              ),
                                            project.mode === "automatic"
                                              ? `Retrying ${s.title} and continuing Autopilot.`
                                              : `Retrying ${s.title}.`,
                                          )
                                        }
                                      >
                                        Retry
                                      </button>
                                    )}
                                  </div>
                                </article>
                              );
                            })}
                          </div>
                        ) : (
                          <Empty
                            title="A story starts with one scene"
                            description="Add a scene, write its prompts, or let your AI Director develop the storyboard."
                            action={
                              <Button onClick={() => go("AI Director")}>
                                <Sparkles size={16} />
                                Open AI Director
                              </Button>
                            }
                          />
                        )}
                      </section>
                      {scene && (
                        <SceneInspector
                          key={scene.id}
                          scene={scene}
                          taskTarget={taskTarget?.sceneId === scene.id ? taskTarget : undefined}
                          project={project}
                          workflows={models.data || []}
                          view={
                            page === "Image Studio"
                              ? "image"
                              : page === "Video Studio"
                                ? "video"
                                : "story"
                          }
                          busy={busy}
                          askDirector={() => go("AI Director")}
                          act={act}
                          produce={produce}
                          close={() => { setTaskTarget(undefined); setSelected(""); }}
                        />
                      )}
                    </div>
                  ) : page === "AI Director" ? (
                    <DirectorPage
                      key={project.id}
                      project={project}
                      selectedScene={selected}
                      models={data?.services.ollama.models || []}
                      act={act}
                    />
                  ) : page === "Timeline" ? (
                    <TimingCaptions onSeek={seconds=>previewSeek.current?.(seconds)} key={'timing-'+project.id} project={project} act={act} busy={busy} goSetup={()=>go('Setup')} models={data?.services.ollama.models||[]} goPlanning={()=>go('AI Director')}/>
                  ) : page === "Exports" ? (
                    <SaveVideoPage
                      key={project.id}
                      busy={busy}
                      project={project}
                      jobs={jobs}
                      act={act}
                      go={go}
                      renderMedia={(a) => <Media asset={a} controls />}
                    />
                  ) : null}
                </>
              )}
          </div>
        </main>
      </div>
      <AnimatePresence>
        {toast && (
          <motion.div
            className="toast"
            role={toast.tone === "warning" || toast.tone === "error" ? "alert" : "status"}
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
          >
            {toast.tone === "warning" || toast.tone === "error" ? (
              <CircleAlert size={17} aria-hidden="true" />
            ) : (
              <Check size={17} aria-hidden="true" />
            )}
            <span>{toast.text}</span>
            <button
              aria-label="Dismiss notification"
              onClick={() => setToast(null)}
            >
              <X size={15} />
            </button>
          </motion.div>
        )}
      </AnimatePresence>
      {pairOpen && (
        <PairDialog key={launchCode || "manual"}
          launchCode={launchCode}
          close={closePair}
          connected={() => {
            const next = afterPair.current;
            closePair();
            void refresh();
            notify("Your private studio is connected.");
            next?.();
          }}
        />
      )}
      {newOpen && (
        <NewVideoWizard
          close={() => setNewOpen(false)}
          create={(v) => newProject(v.title, v.brief, false, v)}
          problem={problem}
          busy={busy}
          models={data?.services.ollama.models || []}
        />
      )}
      {searchOpen && <StudioSearch productions={shows} openProduction={openShow} projects={data?.projects || []} tools={SEARCH_NAV}
        choose={choose} go={go} close={() => setSearchOpen(false)} />}
    </div>
  );
}

function ServiceCard({
  icon: Icon,
  title,
  status,
  detail,
  good,
}: {
  icon: LucideIcon;
  title: string;
  status: string;
  detail: string;
  good: boolean;
}) {
  return (
    <div className="status-card">
      <div className="status-card-top">
        <Icon size={19} />
        <span>{title}</span>
        <span className={`status-dot ${good ? "online" : ""}`} />
      </div>
      <strong>{status}</strong>
      <small>{detail}</small>
    </div>
  );
}
function PairDialog({
  close,
  connected,
  launchCode,
}: {
  close: () => void;
  connected: () => void;
  launchCode: string;
}) {
  const connection = useConnection();
  const [url, setUrl] = useState(launchCode && location.origin === localAgentUrl ? localAgentUrl : connection.url);
  const [code, setCode] = useState(launchCode);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const attempted = useRef(false);
  const mounted = useRef(true);
  async function connect() {
    setWorking(true);
    setError("");
    try {
      const input = readPairingInput(code, url);
      const value = await request("/api/pair", {
        code: input.code,
        label: "SceneFlow browser",
      }, "POST", { url: input.origin, token: "" });
      if (!mounted.current) return;
      connection.set(input.origin, value.token);
      connected();
    } catch (e) {
      if (mounted.current) setError((e as Error).message);
    } finally {
      if (mounted.current) setWorking(false);
    }
  }
  useEffect(() => {
    mounted.current = true;
    if (launchCode && location.origin === localAgentUrl && !attempted.current) {
      attempted.current = true;
      void connect();
    }
    return () => { mounted.current = false; };
  }, []);
  return (
    <div className="modal-backdrop">
      <section
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="pair-title"
      >
        <button
          className="modal-close"
          aria-label="Close pairing"
          onClick={close}
        >
          <X size={19} />
        </button>
        <div className="modal-symbol">
          <Link2 size={25} />
        </div>
        <h2 id="pair-title">Connect this browser</h2>
        <p>
          Open your SceneFlow shortcut on this PC, or double-click Open SceneFlow.cmd in the installation folder. Use the browser it opens.
        </p>
        <p>To continue here instead, choose Settings, then “Create a connection link” in the connected browser. Paste that link below.</p>
        <form onSubmit={(event) => { event.preventDefault(); if (!working) void connect(); }}>
          <label>
            Connection link or pairing code
            <input
              autoFocus
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoComplete="off"
              placeholder="Paste your connection link"
              aria-invalid={!!error}
              aria-describedby={error ? "pair-error" : undefined}
              required
            />
          </label>
          <details>
            <summary>Using a code? Check the studio address</summary>
            <label>Address<input value={url} onChange={(e) => setUrl(e.target.value)} type="url" required /></label>
          </details>
          {error && <div id="pair-error" className="inline-error" role="alert">{error}</div>}
          <Button type="submit" primary disabled={working}>
            {working ? (
              <LoaderCircle className="spin" size={16} />
            ) : (
              <ShieldCheck size={16} />
            )}
            {working ? "Connecting…" : "Connect browser"}
          </Button>
        </form>
        <div className="pair-note">
          <Lock size={14} /> Only your paired browser can access local projects.
        </div>
      </section>
    </div>
  );
}
function SceneInspector({
  scene,
  project,
  workflows,
  act,
  produce,
  close,
  view,
  busy,
  askDirector,
  taskTarget,
}: {
  scene: Scene;
  project: Project;
  workflows: Workflow[];
  act: any;
  produce: (s: string) => void;
  close: () => void;
  view: "story" | "image" | "video";
  busy: boolean;
  askDirector: () => void;
  taskTarget?: ActivityTarget;
}) {
  const legacyKey = "sceneflow.draft." + scene.id;
  const draft = useRecoverableDraft(
    "scene." + scene.id,
    { title: scene.title, body: scene.body },
    scene.revision,
    (v) => typeof v?.title === "string" && !!v?.body,
    () => {
      try {
        const old = JSON.parse(localStorage.getItem(legacyKey) || "null");
        return old && Number.isInteger(old.revision)
          ? {
              value: { title: old.title, body: old.body },
              revision: old.revision,
            }
          : null;
      } catch {
        return null;
      }
    },
  );
  const { title, body } = draft.value;
  const dirty = draft.dirty,
    baseRevision = draft.revision;
  const setTitle = (title: string) => draft.setValue((v) => ({ ...v, title }));
  const setBody = (body: Record<string, any>) =>
    draft.setValue((v) => ({ ...v, body }));
  const change = (key: string, value: any) =>
    setBody({ ...body, [key]: value });
  const [tab, setTab] = useState(taskTarget?.tab || (view === "story" && !taskTarget?.assetId ? "Direction" : "Takes"));
  const inspector = useRef<HTMLElement>(null);
  const targetAsset = taskTarget?.assetId || (taskTarget?.jobId && scene.assets.find(asset => asset.job_id === taskTarget.jobId)?.id);
  useEffect(() => {
    if (!taskTarget || !inspector.current) return;
    const take = targetAsset && document.getElementById("take-" + targetAsset);
    const el = take || inspector.current;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: "start" });
  }, [taskTarget, targetAsset]);
  const versions = scene.assets.filter(
    (a) =>
      (view === "story"
        ? ["image", "video"].includes(a.kind)
        : a.kind === view) && a.metadata.role !== "edit_mask",
  );
  const selectedVideo = scene.assets.find(
    (a) => a.id === scene.selected_video_id,
  );
  useEffect(() => {
    try {
      if (
        !dirty ||
        localStorage.getItem("sceneflow.safe-draft.scene." + scene.id)
      )
        localStorage.removeItem(legacyKey);
    } catch {}
  }, [dirty, body, title]);
  const selectedImage = scene.assets.find(
    (a) => a.id === scene.selected_image_id,
  );
  return (
    <aside ref={inspector} tabIndex={-1} className="inspector scene-editor" data-view={view}>
      <div className="inspector-header">
        <span>
          <SlidersHorizontal size={16} /> {scene.title} · {project.title}
        </span>
        <button
          className="icon-button"
          aria-label="Close scene inspector"
          onClick={close}
        >
          <X size={17} />
        </button>
      </div>
      <div className="inspector-tabs" role="tablist" aria-label="Scene editing">
        {["Direction", "Takes", "Settings", "History"].map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            tabIndex={tab === t ? 0 : -1}
            aria-controls={"scene-panel-" + scene.id}
            id={"scene-tab-" + scene.id + t}
            onKeyDown={(e) => {
              const names = ["Direction", "Takes", "Settings", "History"];
              const index = names.indexOf(t);
              const next =
                e.key === "ArrowRight"
                  ? (index + 1) % 4
                  : e.key === "ArrowLeft"
                    ? (index + 3) % 4
                    : e.key === "Home"
                      ? 0
                      : e.key === "End"
                        ? 3
                        : -1;
              if (next >= 0) {
                e.preventDefault();
                setTab(names[next]);
                e.currentTarget.parentElement
                  ?.querySelectorAll<HTMLElement>("[role=tab]")
                  [next]?.focus();
              }
            }}
            className={tab === t ? "selected" : ""}
            onClick={() => setTab(t)}
          >
            {
              {
                Direction: "Describe",
                Takes: "Versions",
                Settings: "Advanced",
                History: "History",
              }[t]
            }
          </button>
        ))}
      </div>
      <div className="scene-current-preview">
        <p>
          {view === "video" && selectedVideo
            ? "Clip currently in use"
            : "Starting photo currently in use"}
        </p>
        {view === "video" && selectedVideo ? (
          <Media asset={selectedVideo} controls />
        ) : selectedImage ? (
          <Media asset={selectedImage} controls />
        ) : (
          <p className="media-placeholder">
            Create or import a starting photo, then choose it for this scene.
          </p>
        )}
        <p className="muted">
          Earlier versions remain available. You can change your choice.
        </p>
        <button className="button" onClick={askDirector}>
          Ask the Director about this scene
        </button>
      </div>
      <div
        className="inspector-content"
        role="tabpanel"
        id={"scene-panel-" + scene.id}
        aria-labelledby={"scene-tab-" + scene.id + tab}
      >
        <DraftNotice draft={draft} />
        {tab === "Direction" ? (
          <>
            <label>
              Scene title
              <input
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value);
                }}
              />
            </label>
            <label>
              Scene brief
              <textarea
                rows={3}
                value={body.summary || ""}
                onChange={(e) => change("summary", e.target.value)}
              />
            </label>
            <label>
              <span>
                <ImageIcon size={14} />
                What does the starting picture look like?
              </span>
              <textarea
                rows={6}
                value={body.image_prompt || ""}
                onChange={(e) => change("image_prompt", e.target.value)}
                placeholder="Describe the starting composition, lighting, characters and visual style…"
              />
            </label>
            <label>
              <span>
                <Video size={14} />
                What should move?
              </span>
              <textarea
                rows={6}
                value={body.video_prompt || ""}
                onChange={(e) => change("video_prompt", e.target.value)}
                placeholder="Describe what moves, how the camera behaves, and where the action ends…"
              />
            </label>
            <label>
              Things to avoid · optional
              <textarea
                rows={2}
                value={body.negative_prompt || ""}
                onChange={(e) => change("negative_prompt", e.target.value)}
              />
            </label>
            <div className="setup-tool">
              <strong>Scene dialogue &amp; cast</strong>
              {Array.isArray(body.characters_on_screen) && body.characters_on_screen.length > 0 && (
                <p className="muted">On screen: {body.characters_on_screen.join(", ")}</p>
              )}
              {(Array.isArray(body.dialogue) ? body.dialogue : []).map((line: any, idx: number) => (
                <div key={idx} className="form-grid" style={{ alignItems: "end", marginTop: 6 }}>
                  <label>
                    Speaker
                    <input
                      value={line?.speaker || ""}
                      maxLength={80}
                      placeholder="Character name"
                      onChange={(e) => {
                        const next = [...(body.dialogue || [])];
                        next[idx] = { ...(next[idx] || { text: "", delivery: "" }), speaker: e.target.value };
                        change("dialogue", next);
                      }}
                    />
                  </label>
                  <label>
                    Delivery
                    <input
                      value={line?.delivery || ""}
                      maxLength={200}
                      placeholder="Acting tone"
                      onChange={(e) => {
                        const next = [...(body.dialogue || [])];
                        next[idx] = { ...(next[idx] || { speaker: "", text: "" }), delivery: e.target.value };
                        change("dialogue", next);
                      }}
                    />
                  </label>
                  <label style={{ gridColumn: "1 / -1" }}>
                    Spoken line
                    <input
                      value={line?.text || ""}
                      maxLength={600}
                      placeholder="What does this character say?"
                      onChange={(e) => {
                        const next = [...(body.dialogue || [])];
                        next[idx] = { ...(next[idx] || { speaker: "", delivery: "" }), text: e.target.value };
                        change("dialogue", next);
                      }}
                    />
                  </label>
                  <button
                    type="button"
                    className="button"
                    onClick={() => {
                      const next = (body.dialogue || []).filter((_: any, i: number) => i !== idx);
                      change("dialogue", next);
                    }}
                  >
                    Remove line
                  </button>
                </div>
              ))}
              {(!Array.isArray(body.dialogue) || body.dialogue.length < 6) && (
                <button
                  type="button"
                  className="button"
                  style={{ marginTop: 8 }}
                  onClick={() => {
                    const next = [...(Array.isArray(body.dialogue) ? body.dialogue : []), { speaker: "", text: "", delivery: "" }];
                    change("dialogue", next);
                  }}
                >
                  Add dialogue line
                </button>
              )}
              {(body.narration || project.settings?.audio_style === "narration") && (
                <label style={{ marginTop: 8 }}>
                  Narration · optional
                  <textarea
                    rows={2}
                    value={body.narration || ""}
                    onChange={(e) => change("narration", e.target.value)}
                  />
                </label>
              )}
              <label style={{ marginTop: 8 }}>
                Sound effect cue · optional
                <input
                  value={body.sound_effect || ""}
                  maxLength={500}
                  placeholder="Ambient or foley cue for this scene"
                  onChange={(e) => change("sound_effect", e.target.value)}
                />
              </label>
            </div>
            <div className="revision-note">
              <Lock size={12} /> Revision {scene.revision}. Active renders keep
              their original instructions.
            </div>
            {dirty && (
              <p className="muted">
                {body.image_prompt !== scene.body.image_prompt ||
                body.image_workflow !== scene.body.image_workflow
                  ? "This change needs a new still and animation. Earlier takes remain available."
                  : "Motion and timing changes reuse the selected still and need a new animation."}
              </p>
            )}
            <Button
              primary
              disabled={!dirty || draft.conflict || busy}
              onClick={() =>
                act(async () => {
                  const result = await request(
                    "/api/scenes/" + scene.id,
                    { revision: baseRevision, title, body },
                    "PATCH",
                  );
                  draft.adopt(
                    { title: result.title, body: result.body },
                    result.revision,
                  );
                  return result;
                }, "New scene revision saved. Active jobs keep their original settings.")
              }
            >
              <Save size={15} />
              Save direction
            </Button>
          </>
        ) : tab === "Settings" ? (
          <>
            <label>
              Image workflow
              <select
                value={body.image_workflow || ""}
                onChange={(e) =>
                  change("image_workflow", e.target.value || null)
                }
              >
                <option value="">Inherit project default</option>
                {workflows
                  .filter((w) => w.task === "text_to_image")
                  .map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name} · {w.status}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Video workflow
              <select
                value={body.video_workflow || ""}
                onChange={(e) =>
                  change("video_workflow", e.target.value || null)
                }
              >
                <option value="">Inherit project default</option>
                {workflows
                  .filter((w) => w.task === "image_to_video")
                  .map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name} · {w.status}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Duration (seconds)
              <input
                type="number"
                min="1"
                max="5"
                value={body.duration || 3}
                onChange={(e) => change("duration", Number(e.target.value))}
              />
            </label>
            <label>
              Seed
              <input
                type="number"
                min="0"
                value={body.seed || 0}
                onChange={(e) => change("seed", Number(e.target.value))}
              />
            </label>
            <SceneKeyframes
              scene={scene}
              project={project}
              body={body}
              change={change}
              renderMedia={(a) => <Media asset={a} controls />}
            />
            <Button
              primary
              disabled={!dirty || draft.conflict || busy}
              onClick={() =>
                act(async () => {
                  const result = await request(
                    "/api/scenes/" + scene.id,
                    { revision: baseRevision, body },
                    "PATCH",
                  );
                  draft.adopt(
                    { title: result.title, body: result.body },
                    result.revision,
                  );
                  return result;
                }, "Settings saved as a new revision.")
              }
            >
              <Save size={15} />
              Save settings
            </Button>
            <p className="muted">
              Scene overrides are saved independently from project defaults.
            </p>
          </>
        ) : tab === "History" ? (
          <SceneHistory scene={scene} act={act} />
        ) : (
          <>
            {view !== "video" && (
              <CandidateReview
                scene={scene}
                project={project}
                act={act}
                renderMedia={(a) => <Media asset={a} controls />}
              />
            )}
            {versions.length ? (
              versions.map((a, index) => (
                  <div className="take" key={a.id} id={"take-" + a.id} tabIndex={-1}>
                  <h3>
                    {a.kind === "image" ? "Photo" : "Clip"} version{" "}
                    {versions.length - index}
                  </h3>
                  {[scene.selected_image_id, scene.selected_video_id].includes(
                    a.id,
                  ) && <Badge tone="green">Used in this scene</Badge>}
                  <Media asset={a} controls />
                  {a.kind === "image" && (
                    <CorrectionCanvas
                      key={a.id}
                      asset={a}
                      project={project}
                      act={act}
                      renderMedia={(v) => <Media asset={v} controls />}
                    />
                  )}
                  <div>
                    <Badge>{a.kind}</Badge>
                    <Badge tone={a.approved ? "green" : ""}>
                      {a.approved ? "Approved" : "Needs review"}
                    </Badge>
                  </div>
                  <p>Created {new Date(a.created * 1000).toLocaleString()}</p>
                  {featurePhase >= 5 && ["image", "video"].includes(a.kind) && (
                    <details className="quality-details">
                      <summary>Optional AI check & video samples</summary>
                      <AssetQuality asset={a} project={project} act={act} />
                    </details>
                  )}
                  <div className="button-row">
                    <Button
                      primary
                      disabled={
                        busy ||
                        (!!a.approved &&
                          [
                            scene.selected_image_id,
                            scene.selected_video_id,
                          ].includes(a.id))
                      }
                      onClick={() =>
                        act(
                          () => request(`/api/assets/${a.id}/approve`, {}),
                          "Chosen version saved for this scene.",
                        )
                      }
                    >
                      <Check size={16} />
                      {[
                        scene.selected_image_id,
                        scene.selected_video_id,
                      ].includes(a.id) && a.approved
                        ? "In use"
                        : a.kind === "image"
                          ? "Use this photo"
                          : "Use this clip"}
                    </Button>
                  </div>
                  <p className="muted">
                    Choosing a version approves it for this scene. Any next
                    automatic task follows your production mode and pause state.
                  </p>
                </div>
              ))
            ) : (
              <Empty
                icon={ImageIcon}
                title="Your versions will appear here"
                description="Create or import a starting photo to begin."
              />
            )}
          </>
        )}
      </div>
      <div className="inspector-footer">
        <p>
          {dirty
            ? "Save or discard your draft before creating a new version."
            : "Create another version only for this scene. Existing versions stay available."}
        </p>
        <div className="button-row">
          <Button
            onClick={() => produce("selected_still")}
            disabled={featurePhase < 2 || dirty || busy}
          >
            <ImageIcon size={15} />
            Create another photo
          </Button>
          <Button
            primary
            onClick={() => produce("selected_video")}
            disabled={featurePhase < 2 || dirty || busy || !selectedImage}
          >
            <Play size={15} />
            Create another clip
          </Button>
        </div>
        {featurePhase >= 4 && (
          <label className="upload-label">
            Import a clip
            <input
              type="file"
              accept=".mp4,.webm,.mkv,.mov"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file)
                  act(
                    () =>
                      upload(
                        `/api/projects/${project.id}/import-media?scene_id=${scene.id}`,
                        file,
                      ),
                    "Video imported into this scene.",
                  );
              }}
            />
          </label>
        )}
        {featurePhase >= 2 && (
          <label className="upload-label">
            <Upload size={14} />
            Import a photo
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f)
                  act(
                    () => upload(`/api/scenes/${scene.id}/import`, f),
                    "Still imported and linked to this scene.",
                  );
              }}
            />
          </label>
        )}
      </div>
    </aside>
  );
}

function DirectorPage({
  project,
  selectedScene,
  models,
  act,
}: {
  project: Project;
  selectedScene?: string;
  models: any[];
  act: any;
}) {
  const [text, setText] = useState("");
  const [target, setTarget] = useState(selectedScene || "");
  const history = useQuery<any>({
    queryKey: ["director", project.id],
    queryFn: () => request(`/api/projects/${project.id}/director`),
    refetchInterval: 4000,
  });
  const [autoContinue, setAutoContinue] = useState(
    project.mode === "automatic" && !project.scenes.length,
  );
  useEffect(() => {
    setAutoContinue(project.mode === "automatic" && !project.scenes.length);
  }, [project.mode, project.scenes.length]);
  const [allowOperations, setAllowOperations] = useState(false);
  const [model, setModel] = useState(
    project.settings.llm || "auto",
  );
  const [count, setCount] = useState(project.settings.scene_count || 4);
  const canAutoContinue =
    autoContinue && project.mode === "automatic" && !project.scenes.length;
  return (
    <div className="director-layout">
      <section className="director-panel">
        <div className="director-intro">
          <span className="director-orb">
            <Sparkles size={29} />
          </span>
          <span className="eyebrow">YOUR CREATIVE COLLABORATOR</span>
          <h2>Let’s find the story.</h2>
          <p>
            Brainstorm a new direction, develop a storyboard, or refine one
            moment. Your local AI works with your project’s creative context.
          </p>
        </div>
        {history.data?.chat.map((m: any) => (
          <div className="director-answer" key={m.id}>
            <span className="tiny-label">
              {m.role === "user" ? "YOU" : "DIRECTOR"}
            </span>
            <p style={{ whiteSpace: "pre-wrap" }}>{m.content}</p>
          </div>
        ))}
        {history.data?.proposals
          .filter((p: any) => p.status === "pending")
          .map((p: any) => (
            <DirectorProposal
              key={p.id}
              proposal={p}
              project={project}
              apply={() =>
                act(async () => {
                  await request(`/api/proposals/${p.id}/apply`, {});
                  history.refetch();
                }, "Reviewed changes applied.")
              }
              dismiss={() =>
                act(async () => {
                  await request(`/api/proposals/${p.id}/dismiss`, {});
                  history.refetch();
                }, "Your current version was kept.")
              }
            />
          ))}
        {history.data?.commands?.map((command: any) => (
          <p className="muted" key={command.id}>
            {command.operation.replaceAll("_", " ")} · {command.status}
            {command.error ? " · " + command.error : ""}
          </p>
        ))}
        <label className="director-scope">
          Discuss or change
          <select
            aria-label="Director target"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          >
            <option value="">This whole video · {project.title}</option>
            {project.scenes.map((scene, index) => (
              <option key={scene.id} value={scene.id}>
                Scene {index + 1} · {scene.title}
              </option>
            ))}
          </select>
        </label>
        <form
          className="director-composer"
          onSubmit={(e) => {
            e.preventDefault();
            act(async () => {
              await request(`/api/projects/${project.id}/director`, {
                model,
                message: text,
                allow_operations: allowOperations,
                scene_id: target || null,
              });
              setText("");
              history.refetch();
            }, "Director request queued. Follow progress in Generation Queue.");
          }}
        >
          <label>
            <input
              type="checkbox"
              checked={allowOperations}
              onChange={(e) => setAllowOperations(e.target.checked)}
            />{" "}
            Allow proposals to create media or pause/resume work
          </label>
          <textarea
            aria-label="Message your Director"
            rows={4}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="What if the final scene connected back to the opening?"
          />
          <div>
            <select
              aria-label="Creative planning model"
              value={model}
              onChange={(e) => setModel(e.target.value)}
            >
              <option value="auto">Auto — most efficient fit</option>
              {models.filter((m) => !m.remote_host && !m.remote_model).map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
            <Button
              type="submit"
              aria-label="Send to Director"
              primary
              disabled={featurePhase < 3 || (!model && !models.length) || !text}
            >
              <ArrowUp size={17} />
            </Button>
          </div>
        </form>
        <p className="director-privacy">
          <Lock size={12} /> All conversations stay on this computer. GPU
          requests wait for a safe window.
        </p>
      </section>
      <aside className="panel director-context">
        <span className="tiny-label">THE CREATIVE BRIEF</span>
        <h3>{project.title}</h3>
        <p>{project.brief || "Add a creative brief in project settings."}</p>
        <div className="divider" />
        <h4>Plan suggested scenes</h4>
        <label>
          Number of new scenes
          <input
            type="number"
            min="1"
            max="240"
            value={count}
            onChange={(e) => setCount(Number(e.target.value))}
          />
        </label>
        <Button
          primary
          disabled={featurePhase < 3 || (!model && !models.length)}
          onClick={() =>
            act(
              () =>
                canAutoContinue
                  ? request(`/api/projects/${project.id}/autopilot/start`, {
                      model: model || "auto",
                      scene_count: count,
                      auto_prepare: true,
                    })
                  : request(`/api/projects/${project.id}/plan`, {
                      model: model || "auto",
                      scene_count: count,
                      auto_apply: false,
                      auto_continue: false,
                    }),
              canAutoContinue
                ? "Autopilot started. Planning scenes and continuing through MP4 export."
                : "Planning queued for the next safe GPU window.",
            )
          }
        >
          <WandSparkles size={16} />
          {project.scenes.length
            ? "Propose additional scenes"
            : canAutoContinue
              ? "Plan & start Autopilot"
              : "Plan my scenes"}
        </Button>
        {project.mode === "automatic" && !project.scenes.length && (
          <label>
            <input
              type="checkbox"
              checked={autoContinue}
              onChange={(e) => setAutoContinue(e.target.checked)}
            />{" "}
            Apply the new plan and continue through Autopilot
          </label>
        )}
        <p className="muted">
          {project.scenes.length
            ? "Existing scenes stay in place; additional scenes are proposed for your review before applying."
            : canAutoContinue
              ? "Autopilot applies the generated scenes, checks readiness, and continues through stills, video, timeline, and MP4 export."
              : "Review the proposed scenes before applying them."}
        </p>
      </aside>
    </div>
  );
}
function ModelsPage({
  workflows,
  data,
  act,
  refresh,
}: {
  workflows: Workflow[];
  data?: Bootstrap;
  act: any;
  refresh: () => void;
}) {
  const pullQuery = useQuery<{ status: string; model: string; detail: string; progress: number; completed: number; total: number; error: string | null }>({
    queryKey: ["ollama-pull"],
    queryFn: () => request("/api/language-models/pull"),
    refetchInterval: q => q.state.data?.status === "downloading" ? 1500 : false,
  });
  const missingWorkflow = !workflows.length || workflows.some(w => w.status !== "ready");
  return (
    <section>
      {featurePhase >= 4 && <WorkflowImporter act={act} />}
      <div className="section-heading">
        <div>
          <span className="eyebrow">YOUR CREATIVE TOOLKIT</span>
          <h1>Model library</h1>
          <p>
            Manage your ComfyUI image &amp; video workflows and local Ollama story/vision models.
          </p>
        </div>
        <Button
          disabled={featurePhase < 2}
          onClick={() =>
            act(
              () => request("/api/workflows/discover", {}),
              "Local workflow inventory refreshed.",
            )
          }
        >
          <RefreshCw size={15} />
          Check available tools
        </Button>
      </div>
      {missingWorkflow && (
        <section className="panel section">
          <ComfySetup onChange={() => void refresh()} />
        </section>
      )}
      {workflows.length ? (
        <div className="model-grid">
          {workflows.map((w) => (
            <div key={w.id} className="panel model-card">
              <div className="model-icon">
                {w.task === "image_to_video" ? <Video /> : <ImageIcon />}
              </div>
              <Badge tone={w.status === "ready" ? "green" : ""}>
                {w.tested ? "Generation verified" : w.status}
              </Badge>
              <h3>{w.name}</h3>
              <p>
                {w.family} · {short(w.task)}
              </p>
              {w.reasons.map((r, i) => (
                <p key={i} className="muted">
                  {r}
                </p>
              ))}
              <div className="model-capabilities">
                {Object.entries(w.capabilities)
                  .filter(([k, v]) => v === true)
                  .map(([k]) => (
                    <Badge key={k}>{short(k)}</Badge>
                  ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <Empty
          icon={Clapperboard}
          title="Discover your local generators"
          description={
            featurePhase < 2
              ? "Workflow discovery is scheduled for the next build phase."
              : "Start ComfyUI above and click Check available tools to verify installed models and required nodes."
          }
        />
      )}
      <section className="panel section">
        <h3>Local language models (Ollama)</h3>
        <p>
          Story planning and optional AI checking run locally via Ollama. Cloud inference is disabled.
        </p>
        <div className="model-capabilities">
          {data?.services.ollama.connected
            ? (data.services.ollama.models.length
              ? data.services.ollama.models.map((m) => (
                  <Badge key={m.name}>{m.name}</Badge>
                ))
              : <span className="muted">No local Ollama models installed yet.</span>)
            : <span className="muted">Ollama is not connected.</span>}
        </div>
        <div className="button-row">
          {!data?.services.ollama.connected && (
            <Button
              primary
              onClick={() =>
                act(async () => {
                  const res = await request("/api/setup/ollama/start", {});
                  refresh();
                  return res;
                }, "Ollama startup requested.")
              }
            >
              Start Ollama
            </Button>
          )}
          <Button
            primary={!!data?.services.ollama.connected && !data?.services.ollama.models.length}
            disabled={pullQuery.data?.status === "downloading"}
            onClick={() =>
              act(async () => {
                const res = await request("/api/language-models/pull", { model: "qwen3.5:4b" });
                await pullQuery.refetch();
                return res;
              }, "Downloading qwen3.5:4b planner model…")
            }
          >
            {data?.services.ollama.models?.some((m) => m.name.startsWith("qwen3.5:4b"))
              ? "Re-check qwen3.5:4b"
              : "Download efficient planner (qwen3.5:4b)"}
          </Button>
          <Button
            disabled={pullQuery.data?.status === "downloading"}
            onClick={() =>
              act(async () => {
                const res = await request("/api/language-models/pull", { model: "qwen2.5vl:7b" });
                await pullQuery.refetch();
                return res;
              }, "Downloading qwen2.5vl:7b vision QA model…")
            }
          >
            Download vision QA (qwen2.5vl:7b)
          </Button>
        </div>
        {pullQuery.data && pullQuery.data.status !== "idle" && (
          <div className="comfy-review">
            <p role="status">
              {pullQuery.data.model}: {pullQuery.data.detail}
              {pullQuery.data.total > 0 ? ` (${Math.round((pullQuery.data.progress || 0) * 100)}%)` : ""}
            </p>
            {pullQuery.data.status === "downloading" && (
              <progress value={pullQuery.data.progress || 0} max={1} aria-label="Ollama model download progress" />
            )}
            {pullQuery.data.error && <p role="alert">{pullQuery.data.error}</p>}
          </div>
        )}
      </section>
    </section>
  );
}


createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={client}>
      <StudioBoundary>
        <Studio />
      </StudioBoundary>
    </QueryClientProvider>
  </React.StrictMode>,
);

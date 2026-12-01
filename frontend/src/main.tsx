import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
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
import { initialPairCode, request, upload, useConnection } from "./api";
import { pairWithAgent } from "./agent-request";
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
import { FriendlySettings } from "./settings-page";
import { StudioSetup } from "./studio-setup";
import { SoundStudio } from "./sound-studio";
import { ProductionsHub,ProductionNavigator } from './productions';
import type { ProductionSummary } from "./productions";
import { importProjectFootage } from "./import-footage";
import { StudioSearchResults } from "./studio-search";
import { DashboardHome } from "./dashboard-home";
import { EpisodeWorkspace } from "./episode-workspace";
import { StoryMemory } from "./story-memory";
import { TimingCaptions } from './timing-captions';
import { ProjectSteps, NextStep, StoryGuide, HelpPage } from "./guided-project";
import { PAGE_NAMES, STEPS, isScenePhoto, reviewCandidate } from "./flow";
import { hasProductionDraft, NewVideoWizard } from "./new-video";
import { projectLocation } from "./workspace-route";
import { useWorkspaceRoute } from "./use-workspace-route";
import type { CreationDraftKey, NewVideoOptions } from "./new-video";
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
  ["Help", MessageCircle, "studio"],
  ["Setup", SlidersHorizontal, "studio"],
  ["Settings", SettingsIcon, "studio"],
];
const SEARCH_NAV: [string, LucideIcon, string][] = [
  ...NAV,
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
const phase = import.meta.env.VITE_PHASE || "Phase 1 · Foundation";
const featurePhase = Number(import.meta.env.VITE_FEATURE_PHASE || 1);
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
}: {
  asset?: Asset;
  className?: string;
  controls?: boolean;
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
  const { data, refetch } = useQuery({
    queryKey: ["media", asset?.id],
    queryFn: () =>
      request<{ url: string }>(`/api/assets/${asset!.id}/ticket`, {}),
    enabled: !!asset,
    staleTime: 25 * 60 * 1000,
    refetchInterval: 25 * 60 * 1000,
  });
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
  if (failed)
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
  return asset.kind === "video" || asset.kind === "export" ? (
    <video
      {...mediaEvents}
      className={className}
      src={source}
      controls={controls}
      muted={!controls}
      playsInline
      preload="metadata"
    />
  ) : asset.kind === "audio" ? (
    <audio {...mediaEvents} src={source} controls />
  ) : (
    <img className={className} src={source} alt="Scene asset" />
  );
}

function Studio() {
  const cache = useQueryClient();
  const connection = useConnection();
  const reduced = useReducedMotion();
  const [pairOpen, setPairOpen] = useState(!!initialPairCode);
  const [newOpen, setNewOpen] = useState(false);
  const [creationDraft, setCreationDraft] = useState<CreationDraftKey>("new-video");
  const [searchOpen, setSearchOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [toast, setToast] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const actionBusy=useRef(false);
  const [sidebar, setSidebar] = useState(false);
  const { route, navigate } = useWorkspaceRoute(() =>
    setProblem("Save or discard the current draft before leaving. This browser could not protect it.")
  );
  const { page, projectId: active, sceneId: selected, productionId: productionFocus } = route;
  const go = (next: string, sceneId?: string) => {
    if (navigate({ page: next, ...(sceneId === undefined ? {} : { sceneId }), productionId: "", assembly: false }))
      setSidebar(false);
  };
  const choose = (id: string, step?: string, sceneId?: string | null) => {
    const saved = step ? undefined : projectLocation(id);
    if (navigate({ projectId: id, page: step || saved?.page || "Storyboard", sceneId: sceneId ?? saved?.sceneId ?? "", productionId: "", assembly: false }))
      setSidebar(false);
  };
  const openProduction = (id: string, assembly = false) => {
    if (navigate({ page: "Overview", sceneId: "", productionId: id, assembly })) setSidebar(false);
  };
  const openEpisode = (productionId: string, episodeId: string) => {
    if (navigate({page:"Episode", productionId, episodeId, projectId:"", sceneId:"", assembly:false})) setSidebar(false);
  };
  const openActivity = (jobId?: string) => {
    if (navigate({page: "Generation Queue", jobId, sceneId: "", productionId: "", assembly: false})) setSidebar(false);
  };
  const openApproval = (projectId: string, sceneId: string | null, approvalKind: "storyboard" | "photo", assetId?: string | null) => {
    const scene = approvalKind === "photo" ? sceneId || "" : "";
    if (navigate({page: approvalKind === "photo" ? "Image Studio" : "Storyboard", projectId, sceneId: scene, approvalKind, assetId: assetId || undefined})) setSidebar(false);
  };
  const openStorySources = (projectId: string, sceneId: string) => {
    if (navigate({page: "Storyboard", projectId, sceneId, approvalKind: "story"})) setSidebar(false);
  };
  const setSelected = (id: string) => navigate({ sceneId: id });
  const boot = useQuery<Bootstrap>({
    queryKey: ["bootstrap", connection.token, connection.url, active],
    queryFn: () => request("/api/bootstrap?compact_jobs=true&project_id=" + encodeURIComponent(active)),
    placeholderData: (previous, query) =>
      query?.queryKey[1] === connection.token && query?.queryKey[2] === connection.url ? previous : undefined,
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
  const canGenerate = connected && !!data?.services.comfy.connected &&
    ["text_to_image", "image_to_video"].every(task=>models.data?.some(w=>w.task===task && w.status==="ready"));
  const productions = useQuery<ProductionSummary[]>({
    queryKey: ["productions", connection.token],
    queryFn: () => request("/api/productions"),
    enabled: connected && page === "Overview",
    refetchInterval: 10000,
  });
  const resumeProject = data?.projects.find((p) => p.id === active) ?? data?.projects[0];
  const latestPlan = productions.data?.[0];
  const resumeProduction = productions.data?.find((p) => p.id === productionFocus) ??
    (latestPlan && (!resumeProject || (resumeProject.id !== active && latestPlan.updated > resumeProject.updated)) ? latestPlan : undefined);
  const openIdea = (key: CreationDraftKey = "new-video") => {
    setCreationDraft(key);
    setProblem("");
    setNewOpen(true);
    setSidebar(false);
  };
  const scene = project?.scenes.find((s) => s.id === selected);
  const jobs = data?.jobs || [];
  const activeJobs = jobs.filter((j) =>
    ["running", "submitted", "reconciling"].includes(j.status),
  );
  const pending = jobs.filter((j) =>
    ["queued", "waiting", "awaiting_review"].includes(j.status),
  );
  const notify = (message: string) => {
    setToast(message);
    window.setTimeout(() => setToast(""), 5500);
  };
  const refresh = async () => {
    await Promise.allSettled([
      cache.invalidateQueries({ queryKey: ["bootstrap"] }),
      cache.invalidateQueries({ queryKey: ["project"] }),
      cache.invalidateQueries({ queryKey: ["models"] }),
      cache.invalidateQueries({ queryKey: ["activity"] }),
    ]);
  };
  useCompletionNotifications(jobs, notify);
  async function act(fn: () => Promise<any>, success = "Saved") {
    if(actionBusy.current)return;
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
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "k") {
        if (pairOpen || newOpen) return;
        event.preventDefault();
        setSearchOpen((v) => !v);
      }
      if (event.key === "Escape") {
        if (pairOpen) setPairOpen(false);
        else if (newOpen) setNewOpen(false);
        else if (searchOpen) setSearchOpen(false);
        else setSidebar(false);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [pairOpen, newOpen, searchOpen]);
  useEffect(() => {
    if (!pairOpen && !newOpen && !searchOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"]'))
      .find((element) => element.getClientRects().length > 0);
    if (!dialog) return;
    dialog.querySelector<HTMLElement>("input,textarea,button")?.focus();
    const trap = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const items = Array.from(
        dialog.querySelectorAll<HTMLElement>(
          "button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href]",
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
    let cursor: number | undefined;
    const open = async () => {
      try {
        const { ticket, cursor: latest } = await request("/api/events/ticket", {});
        if (stopped) return;
        const first = cursor === undefined;
        cursor ??= latest ?? 0;
        socket = new WebSocket(
          connection.url.replace("http:", "ws:") +
            "/ws?ticket=" +
            encodeURIComponent(ticket) + "&mode=changes&after=" + cursor,
        );
        // The initial HTTP snapshot may have finished before this event ticket was issued.
        if (first) socket.onopen = () => { if (!stopped) void refresh(); };
        let pendingEvents = false;
        socket.onmessage = (event) => {
          if (stopped) return;
          const value = JSON.parse(event.data);
          cursor = value.cursor ?? value.id ?? cursor;
          if (value.kind === "changed") {
            void refresh();
          } else if (value.kind === "heartbeat") {
            if (pendingEvents) void refresh();
            pendingEvents = false;
          } else {
            pendingEvents = true;
          }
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
  const importFootage = (file: File, existingProject?: Project, sceneId?: string) => act(async () => {
    try {
      const saved = await importProjectFootage(file, existingProject, sceneId, id => choose(id, "Timeline"));
      choose(saved.projectId, "Timeline", saved.sceneId);
    } finally {
      await cache.invalidateQueries({queryKey: ["project"]});
    }
  }, "Footage imported.");
  async function newProject(
    title: string,
    brief: string,
    example = false,
    options?: NewVideoOptions,
  ) {
    if (options?.purpose === "episode") {
      return act(async()=>{
        const parent = creationDraft.startsWith("episode.") ? creationDraft.slice("episode.".length) : "";
        const result = await request<{production_id:string; episode_id:string}>("/api/episode-workflows", {
          request_id: options.requestId, ...(options.season && options.season > 1 ? {season: options.season} : {}),
          title, premise: brief.trim(), style: options.style || "",
          target_seconds: (options.episodeMinutes || 20)*60, sequence_seconds: options.sequenceSeconds || 120,
          ...(parent && {production_id:parent}),
        });
        await cache.invalidateQueries({queryKey:["productions"]});
        openEpisode(result.production_id,result.episode_id);
        return result;
      }, "Episode plan created.");
    }
    if(options?.purpose && options.purpose!=='short'){
      return act(async () => {
        const p = await request('/api/productions', { title, brief, purpose: options.purpose });
        await cache.invalidateQueries({ queryKey: ["productions", connection.token] });
        const sequence = p.episodes[0]?.sequences[0];
        if (options.purpose === 'music_video' && sequence) choose(sequence.project_id, 'Timeline');
        else openProduction(p.id);
        return p;
      }, 'Production created. Plan it before making footage.');
    }
    const created = await act(
      async () => {
        let p = await request<Project>("/api/projects", {
          title,
          brief: options
            ? brief + `\nPlanning target: about ${options.length} seconds.`
            : brief,
          mode: options?.mode || "hybrid",
          settings: options
            ? {
                llm: options.model,
                video_shape: options.shape,
                scene_count: Math.ceil(options.length / 4),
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
              }
            : {},
        });
        choose(p.id);
        try {
          if (options) {
            if (options.reference) {
              const imported = await upload(
                `/api/projects/${p.id}/references/import`,
                options.reference,
              );
              p = await request(
                `/api/projects/${p.id}`,
                {
                  revision: p.revision,
                  settings: { reference_asset_ids: [imported.asset_id] },
                },
                "PATCH",
              );
            }
            if (options.plan && options.model && brief.trim()) {
              await request(`/api/projects/${p.id}/plan`, {
                model: options.model,
                scene_count: Math.ceil(options.length / 4),
                auto_apply: false,
                auto_continue: false,
              });
              go("AI Director");
            }
          }
        } catch (error) {
          notify(
            "Your video was created. Setup needs attention: " +
              (error as Error).message,
          );
        }

        if (example) {
          for (const [name, description] of EXAMPLE) {
            await request(`/api/projects/${p.id}/scenes`, {
              title: name,
              body: {
                summary: description,
                image_prompt: `A polished two-dimensional cartoon Halloween starting frame. ${description}. Dark theatrical background, clean bold outlines, expressive composition, space around the character. No text.`,
                video_prompt: `Preserve the exact starting artwork and character design. ${description}. Subtle breathing, one clear readable motion, candlelight flicker. Locked camera, no cuts.`,
                duration: 5,
              },
            });
          }
        }
        return p;
      },
      options ? "" : "Project created",
    );
    if (created) {
      if (!options) choose(created.id);
      if (!options) setNewOpen(false);
    }
    return created;
  }
  async function modeChange(mode: Mode) {
    if (project)
      await act(
        () =>
          request(
            "/api/projects/" + project.id,
            {
              revision: project.revision,
              mode,
              settings: mode === "manual" ? { paused: true } : {},
            },
            "PATCH",
          ),
        mode === "manual"
          ? "Manual mode: active work can finish; new automatic jobs will wait."
          : "Production mode updated. Completed assets are preserved.",
      );
  }
  async function produce(scope: string) {
    if (!project) return;
    if (scope === "all" && !project.scenes.length) {
      if (!project.settings.llm || project.mode === "manual") {
        go("AI Director");
        notify(
          "Add scenes manually, or choose a local planning model to develop the brief.",
        );
        return;
      }
      await act(
        () =>
          request(`/api/projects/${project.id}/plan`, {
            model: project.settings.llm,
            scene_count: project.settings.scene_count || 4,
            auto_apply: project.mode === "automatic",
            auto_continue: project.mode === "automatic",
          }),
        "Planning queued. Hybrid mode presents a proposal for review.",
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
    if (route.approvalKind || route.jobId) return;
    window.scrollTo(0, 0);
    const heading = document.querySelector<HTMLElement>("main h1, main h2");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }, [page, active, route.approvalKind, route.jobId]);
  useEffect(() => {
    if (!route.approvalKind && scene && ["Storyboard", "Image Studio", "Video Studio"].includes(page)) {
      const frame = requestAnimationFrame(() => document.querySelector(".scene-editor")?.scrollIntoView({block:"start"}));
      return () => cancelAnimationFrame(frame);
    }
  }, [scene?.id, page, route.approvalKind]);
  useEffect(() => {
    if (problem && !newOpen && !pairOpen) {
      const banner = document.querySelector<HTMLElement>(".problem-banner");
      banner?.scrollIntoView({ block: "start" });
      banner?.focus();
    }
  }, [problem, newOpen, pairOpen]);
  return (
    <div
      className={
        "app-shell" +
        (scene && ["Storyboard", "Image Studio", "Video Studio"].includes(page)
          ? " scene-open"
          : "")
      }
    >
      <aside className={`sidebar ${sidebar ? "open" : ""}`}>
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
        <div className="workspace-label">YOUR LOCAL STUDIO</div>
        {page !== "Overview" && <button
          className="button primary sidebar-create"
          onClick={() => { if (connected) openIdea(); else { setSidebar(false); setPairOpen(true); } }}
        >
          {connected ? "+ Create a production" : "Connect Studio"}
        </button>}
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
          <div className="local-card">
            <ShieldCheck size={18} />
            <div>
              <strong>Made here. Stays here.</strong>
              <span>Your studio runs on your PC.</span>
            </div>
          </div>
          <button className="agent-button" onClick={() => setPairOpen(true)}>
            <span className={`status-dot ${connected ? "online" : ""}`} />
            <span>
              {connected ? "Studio Agent connected" : "Connect Studio Agent"}
            </span>
            <Link2 size={14} />
          </button>
          <span className="release-label">{phase}</span>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-menu"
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
            <span className="local-tag">
              <Monitor size={13} /> LOCAL FIRST
            </span>
            <button
              className="avatar"
              onClick={() => go("Settings")}
              aria-label="Studio settings"
            >
              SF
            </button>
          </div>
        </header>
        <main>
          {problem && (
            <div className="problem-banner" role="alert" tabIndex={-1}>
              <strong>This action needs attention</strong>
              <details>
                <summary>Show the problem</summary>
                <p>{problem}</p>
              </details>
              <div className="button-row">
                <button className="button" onClick={() => setProblem("")}>
                  Dismiss
                </button>
                <button className="button" onClick={() => go("Help")}>
                  Help
                </button>
              </div>
            </div>
          )}
          <AnimatePresence mode="wait">
            <motion.div
              key={page + (!project ? "" : active)}
              initial={reduced ? false : { opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0 }}
            >
              {page !== "Overview" && (!connection.token || boot.isError) && (
                <div className="connection-banner">
                  <Link2 size={17} />
                  <span>
                    {boot.isError
                      ? "The local agent is unavailable. Your saved work stays on your PC."
                      : "Connect your local Studio Agent to create and manage productions."}
                  </span>
                  <button onClick={() => setPairOpen(true)}>
                    Connect <ArrowRight size={14} />
                  </button>
                </div>
              )}
              {connection.token && boot.isPending ? (
                <section className="panel" role="status">
                  <h2>Reconnecting your local studio…</h2>
                  <p>Loading saved productions and current jobs.</p>
                </section>
              ) : page === "Overview" ? (
                <>
                  <DashboardHome connected={connected} project={resumeProject} production={resumeProduction}
                    importFootage={file=>importFootage(file)} busy={busy} canGenerate={canGenerate}
                    jobs={jobs} connect={() => setPairOpen(true)} openDraft={() => openIdea()}
                    openProject={choose} openProduction={(id) => {
                      openProduction(id);
                      document.getElementById("production-planner")?.focus();
                    }}
                  />
                  {hasProductionDraft() && <button className="button" onClick={() => openIdea("new-production")}>Resume saved production draft</button>}
                  {connected && <ProductionsHub act={act} choose={choose} models={data.services.ollama.models.filter((m:any)=>!m.remote_host)}
                    openEpisode={openEpisode} createEpisode={id=>openIdea(`episode.${id}`)}
                    focusId={productionFocus} productions={productions.data || []} listError={productions.error?.message}
                    refreshList={productions.refetch} assembly={route.assembly} onSelectProduction={openProduction} />}
                  {connected && <section className="section">
                    {data.projects.some(p=>!p.production_id) ? <>
                      <div className="section-heading">
                        <h2>Standalone videos <span>{data.projects.filter(p=>!p.production_id).length}</span></h2>
                      </div>
                      <div className="project-grid">
                        {data.projects.filter(p=>!p.production_id).map((p, index) => (
                          <button
                            key={p.id}
                            className="project-card"
                            onClick={() => choose(p.id)}
                          >
                            <div className={`project-cover cover-${index % 4}`}>
                              {data.assets.find(
                                (a) =>
                                  a.project_id === p.id && a.kind === "image",
                              ) ? (
                                <Media
                                  asset={data.assets.find(
                                    (a) =>
                                      a.project_id === p.id &&
                                      a.kind === "image",
                                  )}
                                />
                              ) : (
                                <>
                                  <div className="cover-lines" />
                                  <Clapperboard size={38} />
                                  <span className="cover-word">
                                    {p.title.split(" ").slice(0, 2).join(" ")}
                                  </span>
                                </>
                              )}
                              <Badge>
                                {MODES.find((m) => m.id === p.mode)?.name}
                              </Badge>
                            </div>
                            <div className="project-card-info">
                              <h3>
                                {p.title}
                                <ArrowUp size={15} />
                              </h3>
                              <span>
                                {p.scene_count || 0} scenes{" "}
                                <span className="separator-dot">·</span> Edited{" "}
                                {new Date(
                                  p.updated * 1000,
                                ).toLocaleDateString()}
                              </span>
                            </div>
                          </button>
                        ))}
                      </div>
                    </> : !resumeProduction && !resumeProject && (
                      <details className="panel sample-project">
                        <summary>Try an example storyboard</summary>
                        <p>Start with eight scenes for a looping Halloween projection.</p>
                        <Button disabled={busy} onClick={() => newProject(
                          "A Springfield Halloween",
                          "An eight-scene cartoon Halloween window projection. Preserve recognizable characters, dark backgrounds, subtle readable motion and a looping atmosphere.",
                          true,
                        )}>Use Halloween starter <ArrowRight size={15} /></Button>
                      </details>
                    )}
                  </section>}
                  {connected && !data.settings.setup_complete && <section className="panel setup-welcome">
                    <h2>Set up this studio</h2><p>Choose where to save your work and which tools to install.</p>
                    <Button onClick={() => go("Setup")}>Setup &amp; downloads</Button>
                  </section>}
                  <ReadinessCoach data={connected ? data : undefined} onSettings={() => go("Settings")} onModels={() => go("Model Library")} />
                  {connected && <section className="studio-status">
                    <div className="section-heading">
                      <div>
                        <h2>Your local studio</h2>
                        <p>A clear view of what’s ready to create.</p>
                      </div>
                      <span className="secure-note">
                        <Lock size={12} /> Private by design
                      </span>
                    </div>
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
                            : "Connect to monitor"}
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
                            "Actual measurements, never estimates"}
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
                  </section>}
                </>
              ) : page === "Episode" ? (
                connected ? <EpisodeWorkspace key={route.episodeId} productionId={route.productionId} episodeId={route.episodeId}
                  act={act} busy={busy} canUseModel={!!data.services.ollama.connected} openProject={choose} openProduction={openProduction} openActivity={openActivity} openStorySources={openStorySources} renderMedia={a=><Media asset={a}/>}/> :
                  <Empty title="Connect your studio to reopen this episode" description="The episode and its checkpoints are saved on your PC." action={<Button primary onClick={()=>setPairOpen(true)}>Connect Studio</Button>}/>
              ) : page === "Help" ? (
                <HelpPage go={go} />
              ) : page === "Generation Queue" ? (
                <ActivityPage
                  openEpisode={openEpisode} focusedJobId={route.jobId} openActivity={openActivity} openApproval={openApproval}
                  projects={data?.projects || []}
                  legacyJobs={data && !data.compact_jobs ? jobs : undefined}
                  act={act}
                  openProjectStep={choose}
                  goSetup={()=>go('Setup')}
                  openProduction={openProduction}
                />
              ) : page === "Setup" ? (
                data ? <StudioSetup act={act} done={() => go("Overview")} /> : <Empty title="Connect your studio first" description="Start SceneFlow on this PC, then connect this browser." action={<Button primary onClick={() => setPairOpen(true)}>Connect</Button>} />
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
                />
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
                  <ProjectStatus project={project} jobs={jobs} act={act} />
                  <ProductionNavigator projectId={project.id} choose={choose} openEpisode={openEpisode}/>
                  <ProjectSteps project={project} page={page} go={go} />
                  <NextStep
                    canGenerate={canGenerate} importFootage={(file,sceneId)=>importFootage(file,project,sceneId)}
                    project={project}
                    openScene={(id, step) => go(step, id)}
                    jobs={jobs}
                    page={page}
                    go={go}
                    act={act}
                    busy={busy}
                  />
                  {page === "Storyboard" && (
                    <><StoryGuide project={project} go={go} act={act} />
                      <StoryMemory key={project.id} project={project} act={act} go={go} choose={choose} initialScene={selected}
                        openStorySources={openStorySources} focusSceneId={route.approvalKind==="story" ? selected : undefined}/></>
                  )}
                  {['Storyboard','Timeline'].includes(page) && <SoundStudio key={project.id} project={project} act={act} renderMedia={(a)=><Media asset={a}/>} goSetup={()=>go('Setup')}/>}
                  {page === "Image Studio" && (
                    <VisualBible
                      key={project.id}
                      project={project}
                      act={act}
                      renderMedia={(a) => <Media asset={a} />}
                    />
                  )}
                  <details className="project-advanced" open={route.approvalKind==="storyboard" || undefined}>
                    <summary>Video settings & advanced controls</summary>
                    <p>
                      {MODES.find((m) => m.id === project.mode)?.description}{" "}
                      Sound can be added in Edit. AI quality checking is{" "}
                      {project.settings.qa_enabled ? "on" : "off"}.
                    </p>
                    <ProductionSettings
                      approvalFocus={route.approvalKind==="storyboard"}
                      key={project.id}
                      project={project}
                      workflows={models.data || []}
                      models={data?.services.ollama.models || []}
                      act={act}
                    />
                    <ProductionInsights project={project} />
                    <BackupPanel project={project} act={act} />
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
                                : "Create photos or clips, compare their versions, and choose what to use."}
                            </p>
                          </div>
                          <Button
                            onClick={() =>
                              act(async () => {
                                const s = await request(
                                  `/api/projects/${project.id}/scenes`,
                                  {
                                    title: `Scene ${project.scenes.length + 1}`,
                                    body: {},
                                  },
                                );
                                setSelected(s.id);
                              }, "Scene added")
                            }
                          >
                            <Plus size={15} />
                            Add scene
                          </Button>
                        </div>
                        {project.scenes.length ? (
                          <div className="scene-grid">
                            {project.scenes.map((s, index) => {
                              const image = reviewCandidate(s, "image") ||
                                s.assets.find((a) => a.id === s.selected_image_id) ||
                                s.assets.find(isScenePhoto);
                              const video = reviewCandidate(s, "video") ||
                                s.assets.find((a) => a.id === s.selected_video_id);
                              const job = jobs.find(
                                (j) =>
                                  j.scene_id === s.id &&
                                  !["superseded", "cancelled"].includes(
                                    j.status,
                                  ),
                              );
                              return (
                                <button
                                  className={`scene-card ${selected === s.id ? "selected" : ""}`}
                                  key={s.id}
                                  onClick={() => setSelected(s.id)}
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
                                          video
                                            ? "green"
                                            : image
                                              ? "cyan"
                                              : job?.status === "failed"
                                                ? "red"
                                                : ""
                                        }
                                      >
                                        {s.body.disabled
                                          ? "Excluded"
                                          : video
                                            ? video.id === s.selected_video_id &&
                                              s.video_current === false
                                              ? "Clip needs updating"
                                              : video.approved && video.id === s.selected_video_id
                                                ? "Clip ready"
                                                : "Review clip"
                                            : image
                                            ? image.id === s.selected_image_id &&
                                                s.image_current === false
                                                ? "Photo needs updating"
                                                : image.approved && image.id === s.selected_image_id
                                                  ? "Photo ready"
                                                  : "Choose a photo"
                                              : job
                                                ? short(job.status)
                                                : "Not started"}
                                      </Badge>
                                      <span>
                                        {
                                          s.assets.filter(isScenePhoto).length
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
                          approvalAssetId={route.approvalKind==="photo" ? route.assetId : undefined}
                          key={scene.id}
                          scene={scene}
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
                          close={() => setSelected("")}
                        />
                      )}
                    </div>
                  ) : page === "AI Director" ? (
                    <DirectorPage
                      project={project}
                      selectedScene={selected}
                      models={data?.services.ollama.models || []}
                      act={act}
                    />
                  ) : page === "Timeline" ? (
                    <>
                    <TimingCaptions key={'timing-'+project.id} project={project} act={act} goSetup={()=>go('Setup')} models={data?.services.ollama.models||[]} goPlanning={()=>go('AI Director')}/>
                    <TimelineEditor
                      go={go}
                      key={project.id}
                      project={project}
                      act={act}
                      renderMedia={(a) => <Media asset={a} controls />}
                    />
                    </>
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
            </motion.div>
          </AnimatePresence>
          <footer className="page-footer">
            <span>
              SceneFlow AI Studio <span>✦</span> A place for your next great
              story.
            </span>
            <span>{phase}</span>
          </footer>
        </main>
      </div>
      <AnimatePresence>
        {toast && (
          <motion.div
            className="toast"
            role="status"
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
          >
            <Check size={17} />
            <span>{toast}</span>
            <button
              aria-label="Dismiss notification"
              onClick={() => setToast("")}
            >
              <X size={15} />
            </button>
          </motion.div>
        )}
      </AnimatePresence>
      {pairOpen && (
        <PairDialog
          close={() => setPairOpen(false)}
          notify={notify}
          refresh={refresh}
        />
      )}
      {newOpen && (
        <div hidden={pairOpen}><NewVideoWizard
          key={creationDraft}
          draftKey={creationDraft}
          openRecoveredEpisode={(productionId,episodeId)=>{openEpisode(productionId,episodeId);setNewOpen(false);}}
          productionTitle={productions.data?.find(p=>creationDraft==="episode."+p.id)?.title}
          visualWorkflows={data?.services.comfy.connected ? models.data : []}
          onConnect={() => setPairOpen(true)}
          connected={connected}
          connecting={!!connection.token && boot.isPending}
          problem={problem}
          close={() => setNewOpen(false)}
          create={(v) => newProject(v.title, v.brief, false, v)}
          busy={busy}
          canUseModel={connected && !!data?.services.ollama.connected}
        /></div>
      )}
      {searchOpen && (
        <div className="modal-backdrop" onClick={() => setSearchOpen(false)}>
          <div
            className="command-modal"
            role="dialog"
            aria-modal="true"
            aria-label="Search studio"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="command-input">
              <Search size={19} />
              <input
                autoFocus
                aria-label="Search productions, episodes, sequences and tools"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search productions, episodes, sequences and tools"
              />
              <kbd>ESC</kbd>
            </div>
            <StudioSearchResults query={search} connected={connected} projects={data?.projects || []}
              tools={SEARCH_NAV} projectId={active} choose={choose} go={go} openEpisode={openEpisode}
              openProduction={openProduction} close={()=>setSearchOpen(false)} clear={()=>setSearch("")}/>
          </div>
        </div>
      )}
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
  notify,
  refresh,
}: {
  close: () => void;
  notify: (s: string) => void;
  refresh: () => void;
}) {
  const connection = useConnection();
  const [url, setUrl] = useState(connection.url);
  const [code, setCode] = useState(initialPairCode);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  async function connect(e: React.FormEvent) {
    e.preventDefault();
    setWorking(true);
    setError("");
    try {
      const paired = await pairWithAgent(url, code);
      connection.set(paired.origin, paired.token);
      refresh();
      notify("Your private studio is connected.");
      close();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setWorking(false);
    }
  }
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
        <span className="eyebrow">YOUR PRIVATE CONNECTION</span>
        <h2 id="pair-title">Bring your studio online.</h2>
        <p>
          Start <code>START_STUDIO.bat</code> on your PC, then enter the pairing
          code from its window. Your files stay on your computer.
        </p>
        <form onSubmit={connect}>
          <label>
            Studio Agent address
            <input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              type="url"
              required
            />
          </label>
          <label>
            Pairing code
            <input
              autoFocus
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoComplete="off"
              placeholder="Enter your local code"
              required
            />
          </label>
          {error && <div className="inline-error">{error}</div>}
          <Button type="submit" primary disabled={working}>
            {working ? (
              <LoaderCircle className="spin" size={16} />
            ) : (
              <ShieldCheck size={16} />
            )}
            Connect securely
          </Button>
        </form>
        <div className="pair-note">
          <Lock size={14} /> Only your paired browser can access local projects.
        </div>
        <a
          href="http://127.0.0.1:8770"
          target="_blank"
          rel="noreferrer"
          className="text-link"
        >
          Having trouble? Open the local interface <ExternalLink size={13} />
        </a>
      </section>
    </div>
  );
}
function SceneInspector({
  approvalAssetId,
  scene,
  project,
  workflows,
  act,
  produce,
  close,
  view,
  busy,
  askDirector,
}: {
  approvalAssetId?: string;
  scene: Scene;
  project: Project;
  workflows: Workflow[];
  act: any;
  produce: (s: string) => void;
  close: () => void;
  view: "story" | "image" | "video";
  busy: boolean;
  askDirector: () => void;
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
  const saveScene = () =>
    act(async () => {
      const saved = await request<Scene>("/api/scenes/" + scene.id, {
        revision: baseRevision,
        title,
        body,
      }, "PATCH");
      draft.acknowledgeSave({ title: saved.title, body: saved.body }, saved.revision);
      return saved;
    }, "Scene changes saved.");
  const [tab, setTab] = useState(view === "story" ? "Direction" : "Takes");
  useEffect(() => {
    if (!approvalAssetId) return;
    setTab("Takes");
    const frame = requestAnimationFrame(() => document.getElementById("review-take-"+approvalAssetId)?.focus());
    return () => cancelAnimationFrame(frame);
  }, [approvalAssetId, view]);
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
    <aside className="inspector scene-editor" data-view={view}>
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
              onClick={saveScene}
            >
              <Save size={15} />
              Save scene changes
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
              onClick={saveScene}
            >
              <Save size={15} />
              Save scene changes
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
                <div className="take" key={a.id} id={"review-take-"+a.id} tabIndex={-1}>
                  {a.id === approvalAssetId && <Badge>Photo requested for this task</Badge>}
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
  const [autoContinue, setAutoContinue] = useState(false);
  const [allowOperations, setAllowOperations] = useState(false);
  const [model, setModel] = useState(
    project.settings.llm || models.find((m) => !m.remote_host)?.name || "",
  );
  const [count, setCount] = useState(4);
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
              <option value="">Select an installed model</option>
              {models.map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
            <Button
              type="submit"
              aria-label="Send to Director"
              primary
              disabled={featurePhase < 3 || !model || !text}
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
            max="40"
            value={count}
            onChange={(e) => setCount(Number(e.target.value))}
          />
        </label>
        <Button
          primary
          disabled={featurePhase < 3 || !model}
          onClick={() =>
            act(
              () =>
                request(`/api/projects/${project.id}/plan`, {
                  model,
                  scene_count: count,
                  auto_apply: autoContinue,
                  auto_continue: autoContinue,
                }),
              "Planning queued for the next safe GPU window.",
            )
          }
        >
          <WandSparkles size={16} />
          {project.scenes.length
            ? "Propose additional scenes"
            : "Plan my scenes"}
        </Button>
        {project.mode === "automatic" && !project.scenes.length && (
          <label>
            <input
              type="checkbox"
              checked={autoContinue}
              onChange={(e) => setAutoContinue(e.target.checked)}
            />{" "}
            Apply the new plan and continue through production
          </label>
        )}
        <p className="muted">
          Review the proposed scenes before applying them. Existing scenes stay
          in place; this adds new scenes.
        </p>
      </aside>
    </div>
  );
}
function ModelsPage({
  workflows,
  data,
  act,
}: {
  workflows: Workflow[];
  data?: Bootstrap;
  act: any;
}) {
  return (
    <section>
      {featurePhase >= 4 && <WorkflowImporter act={act} />}
      <div className="section-heading">
        <div>
          <span className="eyebrow">YOUR CREATIVE TOOLKIT</span>
          <h1>Model library</h1>
          <p>
            Installed files are only the beginning. A workflow must be
            compatible before it can create.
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
      {workflows.length ? (
        <div className="model-grid">
          {workflows.map((w) => (
            <div key={w.id} className="panel model-card">
              <div className="model-icon">
                {w.task === "image_to_video" ? <Video /> : <ImageIcon />}
              </div>
              <Badge tone={w.status === "ready" ? "green" : ""}>
                {w.tested && w.status === "ready" ? "Generation verified" : w.status}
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
              : "Start ComfyUI and refresh discovery to verify installed models and required nodes."
          }
        />
      )}
      <section className="panel section">
        <h3>Local language models</h3>
        <p>
          Planning and optional AI checking can use different installed tools.
          Nothing is downloaded automatically.
        </p>
        <div className="model-capabilities">
          {data?.services.ollama.models.map((m) => (
            <Badge key={m.name}>{m.name}</Badge>
          )) || <span className="muted">Ollama is not connected.</span>}
        </div>
      </section>
    </section>
  );
}
const EXAMPLE = [
  [
    "Homer’s Worst Nightmare",
    "Homer nervously holds a glowing jack-o-lantern as red eyes blink behind him",
  ],
  [
    "Bart’s Chainsaw Prank",
    "Bart reveals a theatrical toy chainsaw with a mischievous grin",
  ],
  [
    "Maggie’s Demonic Transformation",
    "Maggie’s innocent expression changes into a playful supernatural glow",
  ],
  [
    "Mr. Burns the Vampire",
    "Mr. Burns slowly opens his cape beneath a violet moon",
  ],
  [
    "Groundskeeper Willie’s Nightmare",
    "Willie watches a shadow move behind a crooked garden fence",
  ],
  [
    "Homer’s Possessed Donut",
    "A floating donut glows as Homer stares in comic disbelief",
  ],
  [
    "Marge’s Witchcraft",
    "Marge stirs a gently bubbling cauldron with green candlelight",
  ],
  [
    "Lisa’s Skeleton Xylophone",
    "Lisa plays a little skeleton xylophone as its bones softly glow",
  ],
];

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={client}>
      <StudioBoundary>
        <Studio />
      </StudioBoundary>
    </QueryClientProvider>
  </React.StrictMode>,
);

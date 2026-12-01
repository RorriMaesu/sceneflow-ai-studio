import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Link2, Play, Plus } from "lucide-react";
import { request, useConnection } from "./api";
import { nextStep, PAGE_NAMES } from "./flow";
import { ImportFootageButton } from "./import-footage";
import { projectLocation } from "./workspace-route";
import type { Job, Project } from "./types";
import type { ProductionSummary } from "./productions";

interface HomeProps {
  connected: boolean;
  project?: Project;
  production?: ProductionSummary;
  jobs: Job[];
  connect: () => void;
  openDraft: () => void;
  importFootage: (file: File) => void;
  busy: boolean;
  canGenerate: boolean;
  openProject: (id: string, page?: string, sceneId?: string) => void;
  openProduction: (id: string) => void;
}

export function DashboardHome({ connected, project, production, jobs, connect, openDraft, importFootage, busy, canGenerate, openProject, openProduction }: HomeProps) {
  const token = useConnection((state) => state.token);
  const projectId = project?.id;
  const detail = useQuery<Project>({
    queryKey: ["project", projectId, token],
    queryFn: () => request("/api/projects/" + projectId),
    enabled: !!projectId && !production && connected,
  }).data;
  const proposals = useQuery<{proposals: {status: string; base_revision: number}[]}>({
    queryKey: ["director", projectId],
    queryFn: () => request(`/api/projects/${projectId}/director`),
    enabled: !!detail && !detail.scenes.length && !production && connected,
  }).data;
  const remembered = projectId ? projectLocation(projectId) : undefined;
  const next = detail && nextStep(detail, jobs, canGenerate);
  const pendingStory = detail && proposals?.proposals.some((p) => p.status === "pending" && p.base_revision === detail.revision);
  const suggested = pendingStory ? { page: "AI Director", label: "Review your suggested scenes", sceneId: undefined } : next;
  const lastScene = detail?.scenes.find((scene) => scene.id === remembered?.sceneId);
  const resumePage = remembered?.page ?? suggested?.page ?? "Storyboard";
  const resumeScene = remembered ? remembered.sceneId : suggested?.sceneId;
  const title = production?.title ?? project?.title;

  if (connected && title) {
    return <section className="panel resume-panel">
      <h1>Continue {title}</h1>
      {production ? <p>{production.episode_count ? "Open the production plan to resume an episode or chapter." : "Plan the first episode or chapter."}</p> :
        <>{remembered && <p>Last open · {PAGE_NAMES[remembered.page]}{lastScene && " · " + lastScene.title}</p>}
          {suggested && <p>Next step · {suggested.label}</p>}</>}
      <div className="button-row">
        <button className="button primary" onClick={() => production
          ? openProduction(production.id)
          : project && openProject(project.id, resumePage, resumeScene)}>
          <Play size={15} />{production ? "Open production plan" : "Continue editing"}
        </button>
        {project && !production && suggested && remembered && (suggested.page !== resumePage || (suggested.sceneId && suggested.sceneId !== resumeScene)) &&
          <button className="button" onClick={() => openProject(project.id, suggested.page, suggested.sceneId)}>{suggested.label}<ArrowRight size={14} /></button>}
        <button className="button" onClick={openDraft}><Plus size={15} />Create a production</button>
      </div>
    </section>;
  }

  return <section className="hero home-welcome">
    <div className="hero-copy">
      <h1>{connected ? "What would you like to make?" : "Connect your local studio"}</h1>
      <p>{connected ? "Edit a clip you already have, or plan a production from a story idea." : "Open START_STUDIO on your PC, then pair this browser with its code. You can draft an idea here while your studio is offline."}</p>
      <div className="hero-actions">
        {connected && <ImportFootageButton primary onFile={importFootage} busy={busy} />}
        <button className={connected ? "button" : "button primary"} onClick={connected ? openDraft : connect}>
          {connected ? <Plus size={17} /> : <Link2 size={17} />}
          {connected ? "Generate from an idea" : "Connect Studio"}
        </button>
        {!connected && <button className="button" onClick={openDraft}>Draft an idea</button>}
      </div>
      {!connected && <a className="studio-download" href="https://github.com/RorriMaesu/sceneflow-ai-studio/releases/latest" target="_blank" rel="noreferrer">Download the Windows app</a>}
    </div>
    <div className="hero-art" aria-hidden="true">
      <div className="orbit orbit-one" /><div className="orbit orbit-two" />
      <div className="art-frame frame-back"><div className="mountain mountain-back" /><div className="planet" /><span className="frame-dot" /></div>
      <div className="art-frame frame-front"><div className="cinema-sun" /><div className="mountain" /><div className="mountain two" /><div className="frame-grain" /></div>
    </div>
  </section>;
}

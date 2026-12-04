import React, { useEffect, useRef, useState } from "react";
import { readPreference, writePreference } from "./browser-preferences";
import type { Job } from "./types";

export function ReadinessCoach({ children, onSettings, onModels }: {
  children: React.ReactNode;
  onSettings: () => void;
  onModels: () => void;
}) {
  return (
    <details className="panel readiness-coach">
      <summary>AI tools and computer status (optional)</summary>
      <p>ComfyUI can generate pictures and clips. Ollama can help draft a story. You can edit existing footage and export the tutorial film without either tool.</p>
      {children}
      <div className="button-row">
        <button className="button" onClick={onSettings}>Connection settings</button>
        <button className="button" onClick={onModels}>Check installed workflows</button>
      </div>
    </details>
  );
}

export function NotificationSettings() {
  const supported = typeof Notification !== "undefined";
  const [permission, setPermission] = useState(
    supported ? Notification.permission : "unsupported",
  );
  const [enabled, setEnabled] = useState(
    readPreference("sceneflow.notifications") === "on",
  );
  return (
    <details className="panel">
      <summary>Browser alerts while this page is open</summary>
      <p>
        Notify this browser when creating media or saving a video completes or
        fails. The browser must remain open; the local agent keeps producing if
        you close it.
      </p>
      <p>
        Permission: {permission} · {enabled ? "Enabled" : "Off"}
      </p>
      <button
        className="button"
        disabled={!supported}
        onClick={async () => {
          if (enabled) {
            writePreference("sceneflow.notifications", "off");
            setEnabled(false);
            return;
          }
          const result = await Notification.requestPermission();
          setPermission(result);
          if (result === "granted") {
            writePreference("sceneflow.notifications", "on");
            setEnabled(true);
          }
        }}
      >
        {enabled ? "Turn notifications off" : "Enable browser notifications"}
      </button>
    </details>
  );
}

export function useCompletionNotifications(
  jobs: Job[],
  notify: (s: string) => void,
) {
  const known = useRef<Map<string, string>>(new Map());
  const ready = useRef(false);
  useEffect(() => {
    if (!jobs.length) return;
    if (!ready.current) {
      known.current = new Map(jobs.map((j) => [j.id, j.status]));
      ready.current = true;
      return;
    }
    for (const job of jobs) {
      const old = known.current.get(job.id);
      if (
        old &&
        old !== job.status &&
        ["completed", "failed", "needs_attention"].includes(job.status)
      ) {
        const label =
          job.kind === "export"
            ? "MP4 export"
            : job.kind === "plan"
              ? "Scene plan"
              : job.kind === "image"
                ? "Photo"
                : job.kind === "video"
                  ? "Motion clip"
                  : "Studio task";
        const outcome =
          job.status === "completed"
            ? "is ready"
            : job.status === "failed"
              ? "needs review after a failure"
              : "needs your attention";
        const message = `${label} ${outcome}.`;
        notify(message);
        if (
          typeof Notification !== "undefined" &&
          Notification.permission === "granted" &&
          readPreference("sceneflow.notifications") === "on" &&
          document.hidden
        )
          new Notification("SceneFlow", { body: message, tag: job.id });
      }
      known.current.set(job.id, job.status);
    }
  }, [jobs.map((j) => j.id + ":" + j.status).join("|")]);
}

export class StudioBoundary extends React.Component<
  React.PropsWithChildren,
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (this.state.failed)
      return (
        <main className="fatal-recovery">
          <h1>Your saved studio is still on your PC.</h1>
          <p>
            The interface encountered a problem. Reload to reconnect to the
            agent. Saved projects, takes and active generation remain with the
            local agent.
          </p>
          <button className="button primary" onClick={() => location.reload()}>
            Reload studio
          </button>
        </main>
      );
    return this.props.children;
  }
}

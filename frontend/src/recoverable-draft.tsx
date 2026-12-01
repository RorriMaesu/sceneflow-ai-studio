import { useEffect, useState } from "react";
import { applySavedDraft, changed, readDraft, writeDraft, draftConflicts } from "./draft-store";
import type { DraftRecord } from "./draft-store";

export function useRecoverableDraft<T>(
  key: string,
  server: T,
  revision: number,
  valid: (v: any) => boolean,
  legacy?: () => { value: T; revision: number } | null,
  protectTab = false,
) {
  const [record, setRecord] = useState(() => {
    try {
      const saved = (protectTab && readDraft<T>(sessionStorage, key, valid)) || readDraft<T>(localStorage, key, valid);
      if (saved)
        return changed(saved.value, server)
          ? saved
          : { version: 1 as const, value: server, baseline: server, revision };
      const old = legacy?.();
      return {
        version: 1 as const,
        value: old && valid(old.value) ? old.value : server,
        baseline: server,
        revision: old && valid(old.value) ? old.revision : revision,
      };
    } catch {
      return { version: 1 as const, value: server, baseline: server, revision };
    }
  });
  const [storageError, setStorageError] = useState("");
  const dirty = changed(record.value, record.baseline);
  const conflict = dirty && draftConflicts(record.revision, revision);
  useEffect(() => {
    const eventName = "sceneflow-draft-saved." + key;
    const onSave = (event: Event) => {
      const { submitted, value, revision: savedRevision } = (event as CustomEvent<{
        submitted: DraftRecord<T>; value: T; revision: number;
      }>).detail;
      setRecord((current) => applySavedDraft(current, submitted, value, savedRevision));
    };
    window.addEventListener(eventName, onSave);
    return () => window.removeEventListener(eventName, onSave);
  }, [key]);
  useEffect(() => {
    try {
      if (protectTab) writeDraft(sessionStorage, key, record);
      writeDraft(localStorage, key, record);
      window.dispatchEvent(new Event("sceneflow-draft-changed"));
      setStorageError("");
    } catch {
      setStorageError(
        "This browser could not protect your draft. Save your changes before leaving this screen.",
      );
    }
  }, [key, record]);
  useEffect(() => {
    if (
      revision > record.revision &&
      (!dirty || !changed(record.value, server))
    )
      setRecord({ version: 1, value: server, baseline: server, revision });
  }, [revision, dirty]);
  useEffect(() => {
    if (!dirty || !storageError) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, storageError]);
  const setValue = (next: T | ((old: T) => T)) =>
    setRecord((r) => ({
      ...r,
      value: typeof next === "function" ? (next as (v: T) => T)(r.value) : next,
    }));
  const adopt = (value: T, base: number) => {
    const next = {
      version: 1 as const,
      value,
      baseline: value,
      revision: base,
    };
    try {
      if (protectTab) writeDraft(sessionStorage, key, next);
      writeDraft(localStorage, key, next);
      window.dispatchEvent(new Event("sceneflow-draft-changed"));
      setStorageError("");
    } catch {
      setStorageError(
        "This browser could not update its protected draft. Reopen this screen before making more changes.",
      );
    }
    setRecord(next);
  };
  const acknowledgeSave = (value: T, savedRevision: number) => {
    // The user may have edited again, or reopened this scene while the save was pending.
    try {
      for (const storage of (protectTab ? [sessionStorage,localStorage] : [localStorage])) {
        const stored = readDraft<T>(storage, key, valid);
        if (stored) writeDraft(storage, key, applySavedDraft(stored, record, value, savedRevision));
      }
    } catch {
      setStorageError("This browser could not update its protected draft.");
    }
    window.dispatchEvent(new CustomEvent("sceneflow-draft-saved." + key, {
      detail: { submitted: record, value, revision: savedRevision },
    }));
    window.dispatchEvent(new Event("sceneflow-draft-changed"));
  };
  return {
    value: record.value,
    baseline: record.baseline,
    setValue,
    revision: record.revision,
    dirty,
    conflict,
    storageError,
    adopt,
    acknowledgeSave,
    discard: () => adopt(server, revision),
  };
}

export function DraftNotice({
  draft,
  savedLabel = "All changes saved to your local studio.",
}: {
  draft: {
    dirty: boolean;
    conflict: boolean;
    storageError: string;
    discard: () => void;
  };
  savedLabel?: string;
}) {
  return (
    <div
      data-unprotected={draft.dirty && draft.storageError ? "true" : undefined}
      className={
        "draft-notice" +
        (draft.conflict || draft.storageError ? " draft-warning" : "")
      }
    >
      <p role={draft.conflict || draft.storageError ? "alert" : "status"}>
        {draft.storageError ||
          (draft.conflict
            ? "A newer saved version exists. Your draft is protected here. Review it before replacing or discarding anything."
            : draft.dirty
              ? "Draft protected in this browser · save to apply your changes."
              : savedLabel)}
      </p>
      {draft.dirty && (
        <button className="button" onClick={draft.discard}>
          Discard draft and use saved version
        </button>
      )}
    </div>
  );
}

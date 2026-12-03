import { useEffect, useRef, useState } from "react";
import { changed, readDraft, writeDraft, draftAfterSave, draftConflicts, markUnstoredDraft } from "./draft-store";

export function useRecoverableDraft<T>(
  key: string,
  server: T,
  revision: number,
  valid: (v: any) => boolean,
  legacy?: () => { value: T; revision: number } | null,
) {
  const [record, setRecord] = useState(() => {
    try {
      const saved = readDraft<T>(localStorage, key, valid);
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
  const latest = useRef(record);
  const mounted = useRef(true);
  const updateRecord = (next: typeof record) => {
    latest.current = next;
    if (mounted.current) setRecord(next);
  };
  const dirty = changed(record.value, record.baseline);
  const conflict = dirty && draftConflicts(record.revision, revision);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      markUnstoredDraft(key, false);
      window.dispatchEvent(new Event("sceneflow-draft-changed"));
    };
  }, [key]);
  useEffect(() => {
    try {
      writeDraft(localStorage, key, record);
      markUnstoredDraft(key, false);
      setStorageError("");
    } catch {
      markUnstoredDraft(key, dirty);
      setStorageError(
        "This browser could not protect your draft. Save your changes before leaving this screen.",
      );
    }
    window.dispatchEvent(new Event("sceneflow-draft-changed"));
  }, [key, record]);
  useEffect(() => {
    if (
      revision > record.revision &&
      (!dirty || !changed(record.value, server))
    )
      updateRecord({ version: 1, value: server, baseline: server, revision });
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
  const setValue = (next: T | ((old: T) => T)) => {
    const current = latest.current;
    updateRecord({ ...current, value: typeof next === "function" ? (next as (v: T) => T)(current.value) : next });
  };
  const adopt = (value: T, base: number, submitted?: T) => {
    let next = { version: 1 as const, value, baseline: value, revision: base };
    if (submitted !== undefined) {
      let pending = latest.current;
      if (!mounted.current) {
        try { pending = readDraft<T>(localStorage, key, valid) ?? pending; } catch { /* Use the last live edit. */ }
      }
      next = draftAfterSave(pending, submitted, value, base);
    }
    const stillDirty = changed(next.value, next.baseline);
    try {
      writeDraft(localStorage, key, next);
      markUnstoredDraft(key, false);
      window.dispatchEvent(new Event("sceneflow-draft-changed"));
      setStorageError("");
    } catch {
      markUnstoredDraft(key, mounted.current && stillDirty);
      setStorageError(
        "This browser could not update its protected draft. Reopen this screen before making more changes.",
      );
    }
    updateRecord(next);
    return stillDirty;
  };
  return {
    value: record.value,
    setValue,
    revision: record.revision,
    dirty,
    conflict,
    storageError,
    adopt,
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

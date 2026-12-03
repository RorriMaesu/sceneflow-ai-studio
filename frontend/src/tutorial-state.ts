export const TUTORIAL_KEY = "sceneflow.tutorial.after-hours.v1";
export const CHAPTERS = ["Project", "Story", "Look & photos", "Motion", "Edit", "Save video"] as const;
export type TutorialTake = "wide" | "close";
export type TutorialSelection = { title: string; take: TutorialTake; trim: 2 | 4; attempt: string };
export type TutorialState = {
  attempt: string;
  chapter: number;
  finished: number;
  title: string;
  ordered: boolean;
  photo: null | "arrival" | "clock";
  take: TutorialTake | null;
  built: boolean;
  trim: 2 | 4;
};
export type TutorialAction =
  | { type: "visit"; chapter: number }
  | { type: "title"; title: string }
  | { type: "order"; ordered: boolean }
  | { type: "photo"; photo: "arrival" | "clock" }
  | { type: "take"; take: TutorialTake }
  | { type: "build" }
  | { type: "trim"; trim: 2 | 4 }
  | { type: "complete" }
  | { type: "restart" };

export function newTutorial(): TutorialState {
  // The attempt ID stays stable for a restored native edit, even after a page refresh.
  const random = new Uint8Array(16);
  globalThis.crypto.getRandomValues(random);
  random[6] = (random[6] & 15) | 64;
  random[8] = (random[8] & 63) | 128;
  const hex = Array.from(random, b => b.toString(16).padStart(2,"0")).join("");
  const attempt = [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join("-");
  return { attempt, chapter: 0, finished: 0, title: "After Hours", ordered: false,
    photo: null, take: null, built: false, trim: 4 };
}

export function canComplete(s: TutorialState): boolean {
  switch (s.chapter) {
    case 0: return !!s.title.trim();
    case 1: return s.ordered;
    case 2: return s.photo === "arrival";
    case 3: return s.take !== null;
    case 4: return s.built;
    case 5: return s.built && s.finished >= 5;
    default: return false;
  }
}

export function tutorialReducer(s: TutorialState, a: TutorialAction): TutorialState {
  function revise<K extends keyof TutorialState>(at: number, field: K, value: TutorialState[K]) {
    if (s.chapter !== at || s[field] === value) return s;
    return { ...s, [field]: value, finished: Math.min(s.finished, at) };
  }
  switch (a.type) {
    case "visit":
      return Number.isInteger(a.chapter) && a.chapter >= 0 && a.chapter < CHAPTERS.length && a.chapter <= s.finished
        ? { ...s, chapter: a.chapter } : s;
    case "title": {
      const title = a.title.slice(0,100);
      if (s.chapter !== 0 || s.title === title || (s.finished > 0 && !title.trim())) return s;
      return { ...s, title };
    }
    case "order": return revise(1, "ordered", a.ordered);
    case "photo": return revise(2, "photo", a.photo);
    case "take": return revise(3, "take", a.take);
    case "build": return revise(4, "built", true);
    case "trim": return s.built ? revise(4, "trim", a.trim) : s;
    case "complete": {
      if (!canComplete(s)) return s;
      const next = s.chapter + 1;
      return { ...s, title: s.title.trim(), finished: Math.max(s.finished, next), chapter: Math.min(next, CHAPTERS.length-1) };
    }
    case "restart": return newTutorial();
  }
}

// Each tab can review a different chapter of the same cut. A restarted exercise
// has a new attempt ID, so pending actions from the old cut cannot change it.
export function tutorialAtChapter(checkpoint: TutorialState, view: TutorialState): TutorialState {
  const chapter = checkpoint.attempt === view.attempt ? Math.min(view.chapter, checkpoint.finished) : checkpoint.chapter;
  return chapter === checkpoint.chapter ? checkpoint : { ...checkpoint, chapter };
}

export function updateTutorialCheckpoint(
  stored: TutorialState | null, view: TutorialState, proposed: TutorialState, action?: TutorialAction,
): TutorialState {
  if (!stored) return proposed;
  if (!action || stored.attempt !== view.attempt || view.chapter > stored.finished) return stored;
  if (action.type === "restart") return proposed;
  const next = tutorialReducer(tutorialAtChapter(stored, view), action);
  // Editing a field in a background chapter shouldn't move the resume point.
  if (action.type !== "visit" && action.type !== "complete") return tutorialAtChapter(next, stored);
  return next;
}

let checkpointDatabase: Promise<IDBDatabase> | undefined;

export async function withTutorialLock(commit: () => void): Promise<void> {
  if (navigator.locks) {
    await navigator.locks.request(TUTORIAL_KEY, commit);
    return;
  }
  // Older browsers serialize read/write transactions on the same IndexedDB
  // store. Keep the checkpoint itself in localStorage for existing installs.
  checkpointDatabase ??= new Promise((resolve, reject) => {
    const open = indexedDB.open("sceneflow-tutorial", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("progress");
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const database = await checkpointDatabase;
  await new Promise<void>((resolve, reject) => {
    const transaction = database.transaction("progress", "readwrite");
    transaction.objectStore("progress").get(TUTORIAL_KEY).onsuccess = commit;
    transaction.oncomplete = () => resolve();
    transaction.onabort = () => reject(transaction.error);
  });
}

export function readTutorial(): TutorialState | null {
  try {
    const obj = JSON.parse(localStorage.getItem(TUTORIAL_KEY) || "null");
    if (!obj || typeof obj.title !== "string" || obj.title.length>100 ||
        typeof obj.attempt !== "string" || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(obj.attempt) ||
        !Number.isInteger(obj.chapter) || obj.chapter < 0 || obj.chapter >= CHAPTERS.length ||
        !Number.isInteger(obj.finished) || obj.finished < obj.chapter || obj.finished > CHAPTERS.length ||
        typeof obj.ordered !== "boolean" || typeof obj.built !== "boolean" ||
        ![null,"arrival","clock"].includes(obj.photo) || ![null,"wide","close"].includes(obj.take) ||
        ![2,4].includes(obj.trim)) return null;
    if ((obj.finished>=1 && !obj.title.trim()) || (obj.finished>=2 && !obj.ordered) ||
        (obj.finished>=3 && obj.photo!=="arrival") || (obj.finished>=4 && !obj.take) ||
        (obj.finished>=5 && !obj.built)) return null;
    return obj as TutorialState;
  } catch {
    return null;
  }
}

export function getTutorialSummary() {
  const s = readTutorial();
  return { started: !!s, completed: s?.finished === CHAPTERS.length, finished: s?.finished ?? 0, total: CHAPTERS.length };
}

export function practiceMovie(s: Pick<TutorialState,"take"|"trim">) {
  return "after-hours-" + (s.take || "wide") + "-" + s.trim + ".mp4";
}

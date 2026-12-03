import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Check, CheckCircle2, ChevronRight, CirclePlay,
  Clapperboard, Download, Film, FolderOpen, Image as PhotoIcon, ListVideo, LockKeyhole,
  MonitorPlay, RefreshCcw, Scissors, X } from "lucide-react";
import { CHAPTERS, TUTORIAL_KEY, canComplete, newTutorial, practiceMovie, readTutorial,
  tutorialAtChapter, tutorialReducer, updateTutorialCheckpoint, withTutorialLock } from "./tutorial-state";
import type { TutorialAction, TutorialSelection, TutorialState } from "./tutorial-state";
import "./studio-tutorial.css";

export { getTutorialSummary } from "./tutorial-state";
export type { TutorialSelection } from "./tutorial-state";

const assets = import.meta.env.BASE_URL + "tutorial/";
const notes = [
  { title: "Name your first production", description: "A train pulls in as the station clock approaches midnight. Keep the title After Hours or give your film a name of its own.",
    studio: "Choose Create a production, then Short video. Give the project a name and describe its action. Manual mode lets you approve each step. A local Director can also propose scenes for you to review." },
  { title: "Open with the arrival", description: "Show us where we are before we see the clock. Move Arrival into the first spot in your storyboard.",
    studio: "Give each scene a single visible action. Add the subject, place and change you want on screen. If the Director drafted the storyboard, review its proposal and apply the scenes you want." },
  { title: "Choose the opening frame", description: "Which photo shows where the train is arriving? Select a photo to see it in the monitor.",
    studio: "Choose a still version to approve it. Motion uses that exact starting photo. You can keep earlier versions and try another if a detail is wrong." },
  { title: "Choose a moving take", description: "Preview either framing, then keep the one you want for the opening shot.",
    studio: "Create a clip from the approved photo. Activity shows queued and running jobs. Play the result, check the subject and camera movement, then choose a version. Revisit the motion prompt if the action reads poorly." },
  { title: "Find the right ending", description: "Join your two shots. Try a shorter or longer ending, then play across the cut to see which one you prefer.",
    studio: "Choose Build from chosen clips. Trim in and Trim out select the section of each take to use. Preview the cut and choose Save edits before exporting. You can add voice or music here." },
  { title: "Save your practice film", description: "Check the running time and prepare the MP4 that matches your edit.",
    studio: "Choose Create finished video to export your most recently saved edit. Follow the job in Activity, then choose Download MP4. Keep the project when you want to make another cut." },
];

const icons = [FolderOpen, ListVideo, PhotoIcon, Clapperboard, Scissors, Download];
const shotData = {
  arrival: { title: "Arrival", detail: "Exterior · wide", image: "arrival-wide.jpg" },
  clock: { title: "Platform clock", detail: "Insert · close-up", image: "clock.jpg" },
};

function useReducedMotion() {
  const [reduce, setReduce] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const change = () => setReduce(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  return reduce;
}

function seconds(value: number) {
  return "0:" + String(Math.floor(value)).padStart(2,"0");
}

function useTutorialProgress() {
  const [state, setState] = useState(() => readTutorial() ?? newTutorial());
  const view = useRef(state);
  const pending = useRef(0);
  const available = useRef(true);
  const [saved, setSaved] = useState(true);

  const show = useCallback((next: TutorialState) => {
    view.current = next;
    setState(next);
  }, []);

  const dispatch = useCallback((action?: TutorialAction) => {
    const previous = view.current;
    const proposed = action ? tutorialReducer(previous, action) : previous;
    if (action && previous === proposed) return;
    show(proposed);
    if (!available.current) return;
    pending.current++;
    const commit = () => {
      try {
        if (!available.current) return;
        const stored = readTutorial();
        const next = updateTutorialCheckpoint(stored, previous, proposed, action);
        if (next !== stored) localStorage.setItem(TUTORIAL_KEY, JSON.stringify(next));
        if (pending.current === 1) show(tutorialAtChapter(next, proposed));
      } catch {
        available.current = false;
        setSaved(false);
      } finally {
        pending.current--;
      }
    };
    void withTutorialLock(commit).catch(() => {
      available.current = false;
      setSaved(false);
    });
  }, [show]);

  useEffect(() => {
    dispatch();
    const sync = (event: StorageEvent) => {
      if (event.key !== TUTORIAL_KEY || pending.current || !available.current) return;
      const latest = readTutorial();
      if (latest) show(tutorialAtChapter(latest, view.current));
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [dispatch, show]);

  return { state, dispatch, saved };
}

interface TutorialProps {
  onClose: () => void;
  onCreate: () => void;
  onOpenPractice: (selection: TutorialSelection) => void;
  busy?: boolean;
}

export function StudioTutorial({ onClose, onCreate, onOpenPractice, busy=false }: TutorialProps) {
  const { state: s, dispatch, saved } = useTutorialProgress();
  const [blankTitle, setBlankTitle] = useState<string | null>(null);
  const [restart, setRestart] = useState(false);
  const [mediaError, setMediaError] = useState(false);
  const [clock, setClock] = useState(0);
  const [mediaVersion, setMediaVersion] = useState(0);
  const [loadedPreview, setLoadedPreview] = useState("");
  const [playbackHint, setPlaybackHint] = useState("");
  const video = useRef<HTMLVideoElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const lastLesson = useRef(s.chapter);
  const reduce = useReducedMotion();
  const index = s.chapter;
  const lesson = notes[index];
  const projectName = blankTitle ?? s.title;
  const hasName = Boolean(projectName.trim());
  const done = s.finished === CHAPTERS.length && index === CHAPTERS.length-1;
  const selectedTake = s.take ?? "wide";
  const selection: TutorialSelection = { title: s.title.trim(), take: selectedTake, trim: s.trim, attempt: s.attempt };
  const assembled = (index === 4 && s.built) || index === 5;
  const shotOrder = s.ordered ? ["arrival","clock"] as const : ["clock","arrival"] as const;
  const movie = assembled ? practiceMovie(s) : index === 3 && s.take ? "arrival-"+s.take+".mp4"
    : index === 0 ? "after-hours-wide-4.mp4" : "";
  const duration = assembled ? 4 + s.trim : index === 0 ? 8 : 4;
  const previewKey = movie + "-" + index + "-" + mediaVersion;
  const canSeek = !!movie && !mediaError && loadedPreview === previewKey;
  const poster = index === 2 && s.photo === "clock" ? "clock.jpg" : "arrival-"+ (index >= 3 ? selectedTake : "wide") + ".jpg";
  const focusTitle = () => {
    const node = heading.current;
    node?.focus({ preventScroll: true });
    if (node) {
      const top = node.getBoundingClientRect().top;
      if (top < 60 || top > window.innerHeight - 80) node.scrollIntoView({ block: "center", behavior: "instant" });
    }
  };

  useEffect(() => { setBlankTitle(null); }, [s.attempt, s.chapter, s.title]);
  useEffect(() => {
    if (lastLesson.current !== s.chapter) {
      lastLesson.current = s.chapter;
      focusTitle();
    }
  }, [s.chapter]);
  useEffect(() => { setClock(0); setMediaError(false); setPlaybackHint(""); }, [previewKey]);
  useEffect(() => { if (reduce) video.current?.pause(); }, [reduce]);

  function complete() {
    dispatch({ type:"complete" });
    if (index===5) requestAnimationFrame(focusTitle);
  }
  function seek(position: number) {
    const el=video.current;
    if (el && el.readyState >= 1) { el.currentTime=position; setClock(position); }
  }
  async function playCut() {
    const el = video.current;
    if (!el || !canSeek) return;
    seek(3);
    try {
      await el.play();
      setPlaybackHint("");
      const bounds = el.getBoundingClientRect();
      if (bounds.top < 60 || bounds.bottom > window.innerHeight) el.scrollIntoView({ block:"center" });
    } catch {
      setPlaybackHint("Press Play in the preview to watch the cut.");
    }
  }
  const studioLocation = ["My productions", ...CHAPTERS.slice(1)][index];
  const practiceFilename = (s.title.trim().replace(/[<>:"/\\|?*\u0000-\u001f]/g,"").slice(0,80) || "After Hours") + ".mp4";
  const advance = (label: string) => (
    <button type="button" className="st-btn st-primary" disabled={!canComplete(s) || (index===0 && !hasName)} onClick={complete}>
      {label}{index === 5 ? <Download size={16}/> : <ArrowRight size={16}/>}
    </button>
  );

  return (
    <section className={"studio-tutorial"+(index > 0 ? " st-followup" : "")} aria-label="Interactive tutorial">
      <header className="st-header">
        <div className="st-heading-group">
          <span className="st-label"><Clapperboard size={16}/> Interactive tutorial</span>
          <h1>Make your first cut</h1>
          <p>Edit a two-shot film with the included footage. All six chapters work offline.</p>
        </div>
        <button type="button" className="st-btn st-quiet" onClick={onClose}><X size={16}/> Leave tutorial</button>
      </header>

      <nav className="st-lessons" aria-label="Tutorial chapters">
        <label className="st-chapter-jump"><span>Chapter</span>
          <select aria-label="Jump to a tutorial chapter" value={index} onChange={e=>dispatch({type:"visit",chapter:Number(e.target.value)})}>
            {CHAPTERS.map((label,n)=><option key={label} value={n} disabled={n>s.finished}>{n+1} of {CHAPTERS.length} · {label}</option>)}
          </select>
        </label>
        {CHAPTERS.map((label,n) => {
          const Icon=icons[n], current=n===index, checked=n<s.finished;
          return <button key={label} type="button" disabled={n>s.finished}
            aria-label={`${n+1}. ${label}${checked ? ", complete":""}`}
            aria-current={current ? "step":undefined} onClick={() => dispatch({ type:"visit", chapter:n })}
            className={"st-chapter"+(current?" st-current":"")+(checked?" st-checked":"")}>
            {checked ? <Check size={16}/> : n>s.finished ? <LockKeyhole size={14}/> : <Icon size={16}/>}
            <span>{label}</span>
          </button>;
        })}
      </nav>

      <div className="st-desk">
        <header className="st-brief">
          <div className={"st-counter"+(done ? " st-complete" : "")}><span>{done ? "Tutorial complete" : "Chapter "+(index+1)+" of "+CHAPTERS.length}</span><span>{CHAPTERS[index]}</span></div>
          <h2 id="st-lesson-heading" tabIndex={-1} ref={heading}>{done ? "Your cut is ready" : lesson.title}</h2>
          <p>{done ? "Open your two shots on the Studio timeline to keep editing or export your own MP4." : lesson.description}</p>
        </header>
        <section className="st-lesson" aria-labelledby="st-lesson-heading">
          <div className="st-controls">
            {index===0 && <>
              <label className="st-field">Practice project name<input maxLength={100} value={projectName} aria-invalid={!hasName}
                aria-describedby={!hasName ? "st-title-hint" : undefined}
                onChange={e=>{
                  const title=e.target.value;
                  setBlankTitle(s.finished > 0 && !title.trim() ? title : null);
                  dispatch({type:"title", title});
                }}
                onKeyDown={e=>{if(e.key==="Enter" && hasName){e.preventDefault();complete();}}}/></label>
              {!hasName && <p id="st-title-hint" className="st-feedback" role="status">Enter a project name to continue.</p>}
              {advance("Create practice project")}
            </>}
            {index===1 && <>
              <div className="st-feedback" role="status">{s.ordered ? "Arrival opens the film. The clock follows." : "The clock is currently first."}</div>
              <button type="button" className="st-btn" onClick={()=>dispatch({type:"order",ordered:!s.ordered})}>
                {s.ordered ? <ArrowDown size={16}/> : <ArrowUp size={16}/>} {s.ordered ? "Move arrival later" : "Move arrival first"}</button>
              {advance("Apply scene order")}
            </>}
            {index===2 && <>
              <div className="st-picks" role="group" aria-label="Starting photos">
                {(["arrival","clock"] as const).map(id=><button type="button" key={id} aria-pressed={s.photo===id}
                  onClick={()=>dispatch({type:"photo",photo:id})}><img src={assets+shotData[id].image} alt=""/>
                  <span>{id==="arrival" ? "Station exterior" : "Clock detail"}</span>{s.photo===id&&<CheckCircle2 size={16}/>}</button>)}
              </div>
              {s.photo && <div role="status" className="st-feedback">{s.photo==="arrival" ? "The train, platform and skyline all fit the opening shot." : "This detail belongs to the second scene. Choose the exterior to establish the station."}</div>}
              {advance("Use this photo")}
            </>}
            {index===3 && <>
              <div className="st-picks" role="group" aria-label="Moving takes">
                {(["wide","close"] as const).map(take=><button type="button" key={take} aria-pressed={s.take===take}
                  onClick={()=>dispatch({type:"take",take})}><img src={assets+"arrival-"+take+".jpg"} alt=""/>
                  <span>{take==="wide" ? "Wide take" : "Close take"}</span>{s.take===take&&<CheckCircle2 size={16}/>}</button>)}
              </div>
              {s.take && <div role="status" className="st-feedback">{s.take==="wide" ? "Wide take. The roof and skyline hold steady while the train arrives." : "Close take. The camera follows the cab and the carriage fills more of the frame."}</div>}
              {advance("Use this take")}
            </>}
            {index===4 && <>
              {!s.built ? <button type="button" className="st-btn st-primary" onClick={()=>dispatch({type:"build"})}><Film size={16}/> Build from chosen clips</button> :
                <><fieldset className="st-trim"><legend>How long should the clock stay on screen?</legend>
                  {([2,4] as const).map(n=><label key={n}><input type="radio" name="st-trim" value={n} checked={s.trim===n} onChange={()=>dispatch({type:"trim",trim:n})}/>{n} seconds</label>)}
                </fieldset>
                <div className="st-feedback" role="status">{s.trim===2 ? "The clock cuts away just before midnight." : "The clock reaches midnight before the film ends."} Your film runs {4+s.trim} seconds.</div>
                <button type="button" className="st-btn" disabled={!canSeek} onClick={playCut}><CirclePlay size={16}/> Play across the cut</button>
                {playbackHint && <p className="st-feedback" role="status">{playbackHint}</p>}
                {advance("Save edits")}</>}
            </>}
            {index===5 && <>
              {!done && <dl className="st-delivery"><div><dt>Picture</dt><dd>768 × 432 · 24 fps</dd></div><div><dt>Length</dt><dd>{4+s.trim} seconds · 2 clips</dd></div>
                <div><dt>Format</dt><dd>MP4 · H.264 · silent</dd></div></dl>}
              {!done ? advance("Prepare practice MP4") : <>
                <button type="button" className="st-btn st-primary" disabled={busy} onClick={()=>onOpenPractice(selection)}><Film size={16}/> Open practice edit in Studio</button>
                <p className="st-export-guide">In Studio, open <strong>Save video</strong> and choose <strong>Create finished video</strong>. When the export finishes, choose <strong>Download MP4</strong>.</p>
                <a className="st-btn" href={assets+practiceMovie(s)} download={practiceFilename}><Download size={16}/> Download practice MP4</a>
                <button type="button" className="st-link" disabled={busy} onClick={onCreate}>Start a new video <ChevronRight size={15}/></button>
              </>}
            </>}
          </div>
          {!done && <details className="st-detail" key={index}><summary>In your studio <ChevronRight size={15}/></summary><p><strong>{studioLocation}. </strong>{lesson.studio}</p></details>}
        </section>
        <section className="st-monitor" aria-label="Practice preview">
          <header className="st-monitor-head"><span><MonitorPlay size={15}/> {index === 1 ? "Storyboard" : assembled ? "Edit preview" : "Preview monitor"}</span>
            <span>{s.title.trim() || "Untitled film"}</span></header>
          {index === 1 ? <div className="st-boards">
            {shotOrder.map((id,n) => <figure key={id} className="st-board">
              <img src={assets+shotData[id].image} alt={id==="arrival" ? "Teal train approaching Meridian Station" : "Enamel clock beneath the platform canopy"}/>
              <figcaption><span>{String(n+1).padStart(2,"0")}</span><div><strong>{shotData[id].title}</strong><small>{shotData[id].detail}</small></div></figcaption>
            </figure>)}
          </div> : <div className="st-screen">
            {movie && !mediaError ? <video key={previewKey} ref={video} controls playsInline muted
              preload="metadata" autoPlay={!reduce && (index===0 || index===3)} poster={assets+poster}
              aria-label={assembled ? "Play the assembled practice edit" : "Play the practice footage"}
              onLoadedMetadata={()=>setLoadedPreview(previewKey)}
              onTimeUpdate={e=>setClock(e.currentTarget.currentTime)} onError={()=>setMediaError(true)}>
              <source src={assets+movie} type="video/mp4" onError={()=>setMediaError(true)}/>
            </video> : <img src={assets+poster} alt={poster==="clock.jpg" ? "Close view of Meridian Station’s platform clock" : "Evening train at the illuminated Meridian Station platform"}/>}
            {mediaError && <div className="st-media-error" role="status">Preview could not load.
              <button type="button" className="st-btn" onClick={()=>{setMediaError(false);setMediaVersion(v=>v+1);}}>Retry preview</button></div>}
          </div>}
          <div className="st-monitor-foot"><span>{index===1 ? "2 scenes" : index===2 ? (s.photo==="clock" ? "Platform clock · detail" : "Arrival · exterior") :
            index===3 ? (s.take ? "Arrival · "+s.take+" take" : "Arrival · selected photo") : assembled ? "Saved takes · 2 clips" : index===4 ? "Arrival · opening frame" : "After Hours · example film"}</span>
            <span>{movie ? seconds(clock)+" / "+seconds(duration) : "16:9"} · 24 fps</span></div>
          {assembled && <div className="st-timeline" aria-label="Practice timeline">
            <div className="st-track-heading"><Film size={14}/><strong>Picture</strong><span>{4+s.trim} seconds</span></div>
            <div className="st-clips">
              <button type="button" disabled={!canSeek} onClick={()=>seek(0)} style={{flex:4}} aria-label="Seek to Arrival, zero seconds">
                <img src={assets+"arrival-"+selectedTake+".jpg"} alt=""/><span>Arrival<small>4 s</small></span></button>
              <button type="button" disabled={!canSeek} onClick={()=>seek(4)} style={{flex:s.trim}} aria-label="Seek to Platform clock, four seconds">
                <img src={assets+"clock.jpg"} alt=""/><span>Platform clock<small>{s.trim} s</small></span></button>
            </div>
            <div className="st-playhead-track" aria-hidden="true"><span style={{left:Math.min(100,clock/duration*100)+"%"}}/></div>
          </div>}
        </section>
      </div>
      <footer className="st-footer">
        <div className="st-progress"><progress value={s.finished} max={CHAPTERS.length} aria-label="Tutorial completion"/>
          <span>{s.finished} of {CHAPTERS.length} complete</span></div>
        <span className="st-saved" role="status">{saved ? "Progress saved in this browser" : "Browser storage is unavailable. Progress lasts for this visit."}</span>
        <div className="st-back-controls">
          {index>0 && <button type="button" className="st-link" onClick={()=>dispatch({type:"visit",chapter:index-1})}><ArrowLeft size={14}/> Back</button>}
          {restart ? <div className="st-reset-prompt"><span>Clear tutorial progress?</span>
            <button type="button" className="st-link" onClick={()=>setRestart(false)}>Keep progress</button>
            <button type="button" className="st-link" onClick={()=>{setRestart(false);dispatch({type:"restart"});requestAnimationFrame(focusTitle);}}>Start over</button></div> :
            <button type="button" className="st-link" onClick={()=>setRestart(true)}><RefreshCcw size={14}/> Restart</button>}
        </div>
      </footer>
    </section>
  );
}

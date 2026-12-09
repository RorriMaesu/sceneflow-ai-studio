import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowRight, Clapperboard, GraduationCap, ImagePlus, Play, Sparkles, WandSparkles, X } from "lucide-react";
import "./studio-home.css";

const QUICK_STARTERS = [
  { label: "Rainy pier lantern", text: "A warm brass lantern swaying on a quiet wooden pier during gentle midnight rain, soft reflections across dark ripples" },
  { label: "Morning coffee studio", text: "Sunlight streaming across a wooden cafe table as steam curls up from a ceramic espresso cup in slow motion" },
  { label: "Neon street runner", text: "A hooded courier pausing beneath glowing neon signs in a misty futuristic alley before stepping into motion" },
  { label: "Cozy forest cottage", text: "Warm amber light glowing inside a moss-roofed storybook cottage surrounded by drifting fireflies at twilight" },
];

interface HomeProps {
  returning: boolean;
  progress: { started: boolean; completed: boolean; finished: number; total: number };
  onTutorial: () => void;
  onShot: () => void;
  onCreate: () => void;
  onSetup?: () => void;
  setupWarning?: string;
  onQuickAutopilot?: (brief: string, shape: string, length: number, references?: File[]) => unknown;
  quickDisabled?: boolean;
  quickBusy?: boolean;
  children: ReactNode;
}

export function StudioHome({
  returning,
  progress,
  onTutorial,
  onShot,
  onCreate,
  onSetup,
  setupWarning,
  onQuickAutopilot,
  quickDisabled,
  quickBusy,
  children,
}: HomeProps) {
  const [quickBrief, setQuickBrief] = useState("");
  const [quickShape, setQuickShape] = useState("landscape");
  const [quickLength, setQuickLength] = useState(15);
  const [quickRefs, setQuickRefs] = useState<File[]>([]);
  const refInput = useRef<HTMLInputElement>(null);
  const inProgress = progress.started && !progress.completed;
  const tutorialAction = progress.completed ? "Open tutorial" : inProgress ? "Resume tutorial" : "Start tutorial";

  async function submitQuick(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleaned = quickBrief.trim();
    if (!cleaned || !onQuickAutopilot || quickDisabled || quickBusy) return;
    const created = await onQuickAutopilot(cleaned, quickShape, quickLength, quickRefs.length ? quickRefs : undefined);
    if (created) {
      setQuickBrief("");
      setQuickRefs([]);
      if (refInput.current) refInput.current.value = "";
    }
  }

  const quickAutopilot = onQuickAutopilot ? (
    <form className="panel quick-autopilot-bar" onSubmit={submitQuick} aria-label="Quick Autopilot">
      <div className="quick-autopilot-copy">
        <strong><Sparkles size={16} aria-hidden="true" /> Quick Autopilot</strong>
        <span>Type an idea and let Studio plan scenes, render photos &amp; clips, add audio, and export an MP4 automatically.</span>
        {setupWarning && onSetup && (
          <button type="button" className="quick-setup-pill" onClick={onSetup}>
            {setupWarning}
          </button>
        )}
      </div>
      <div className="quick-autopilot-controls">
        <input
          type="text"
          maxLength={29000}
          disabled={quickDisabled || quickBusy}
          value={quickBrief}
          onChange={(e) => setQuickBrief(e.target.value)}
          placeholder="Describe your video idea (e.g. A glowing lantern on a rainy midnight pier)..."
          aria-label="Quick Autopilot video description"
        />
        <select
          aria-label="Video shape"
          disabled={quickDisabled || quickBusy}
          value={quickShape}
          onChange={(e) => setQuickShape(e.target.value)}
        >
          <option value="landscape">Wide</option>
          <option value="portrait">Vertical</option>
          <option value="square">Square</option>
        </select>
        <select
          aria-label="Target length"
          disabled={quickDisabled || quickBusy}
          value={quickLength}
          onChange={(e) => setQuickLength(Number(e.target.value))}
        >
          <option value={15}>15s</option>
          <option value={30}>30s</option>
          <option value={60}>1m</option>
          <option value={180}>3m</option>
          <option value={300}>5m</option>
          <option value={600}>10m episode</option>
        </select>
        <label className="button quick-ref-picker" title="Optional character or style reference photos (up to 3)">
          <ImagePlus size={15} aria-hidden="true" />
          <span>{quickRefs.length ? `${quickRefs.length} ref` : "Photo"}</span>
          <input
            ref={refInput}
            type="file"
            multiple
            accept="image/png,image/jpeg,image/webp"
            disabled={quickDisabled || quickBusy}
            onChange={(e) => {
              const chosen = Array.from(e.target.files || []).slice(0, 3);
              setQuickRefs(chosen);
            }}
          />
        </label>
        <button
          type="submit"
          className="button primary"
          disabled={quickDisabled || quickBusy || !quickBrief.trim()}
        >
          {quickBusy ? "Starting…" : "Make video"}
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      </div>
      <div className="quick-starters" aria-label="Starter ideas">
        {QUICK_STARTERS.map((starter) => (
          <button
            key={starter.label}
            type="button"
            className="quick-starter-chip"
            disabled={quickDisabled || quickBusy}
            onClick={() => setQuickBrief(starter.text)}
          >
            {starter.label}
          </button>
        ))}
        {quickRefs.length > 0 && (
          <button
            type="button"
            className="quick-starter-chip"
            disabled={quickDisabled || quickBusy}
            onClick={() => {
              setQuickRefs([]);
              if (refInput.current) refInput.current.value = "";
            }}
          >
            <X size={12} aria-hidden="true" /> Clear {quickRefs.length} photo{quickRefs.length > 1 ? "s" : ""}
          </button>
        )}
      </div>
    </form>
  ) : null;

  const startingPoints = (
    <section className="home-start" aria-label="Ways to start">
      <article className="home-feature">
        <img className="home-feature-still" src={import.meta.env.BASE_URL + "tutorial/after-hours-poster.jpg"} alt="" width="768" height="432" />
        <div className="home-feature-copy">
          <span className="home-feature-type"><GraduationCap size={16} aria-hidden="true" /> Interactive tutorial</span>
          <h2>After Hours</h2>
          <p>Cut a train’s midnight arrival into a short film. The shots are ready for you to edit.</p>
          <button type="button" className="button home-feature-play" onClick={onTutorial}><Play size={15} aria-hidden="true" />{tutorialAction}</button>
          {inProgress && <span className="home-chapters">{progress.finished} of {progress.total} chapters complete</span>}
        </div>
      </article>
      <div className="home-start-options">
        <button type="button" aria-labelledby="home-shot-label" aria-describedby="home-shot-hint" className="home-option shot-option" onClick={onShot}>
          <span className="home-option-icon"><WandSparkles size={21} aria-hidden="true" /></span>
          <span className="home-option-copy"><strong id="home-shot-label">Make an AI shot</strong><span id="home-shot-hint">Describe one action. Check your setup, then turn it into a moving shot.</span></span>
          <ArrowRight className="home-option-arrow" size={18} aria-hidden="true" />
        </button>
        <button type="button" aria-labelledby="home-create-label" aria-describedby="home-create-hint" className="home-option" onClick={onCreate}>
          <span className="home-option-icon"><Clapperboard size={21} aria-hidden="true" /></span>
          <span className="home-option-copy"><strong id="home-create-label">Create a production</strong><span id="home-create-hint">Start a project with your own scenes, footage and timeline.</span></span>
          <ArrowRight className="home-option-arrow" size={18} aria-hidden="true" />
        </button>
      </div>
    </section>
  );
  return <div className="studio-home">
    <h1>{returning ? "Your productions" : "Make your first video"}</h1>
    {quickAutopilot}
    {returning ? <>{children}{startingPoints}</> : <>{startingPoints}{children}</>}
  </div>;
}

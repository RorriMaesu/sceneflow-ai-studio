import { useState, type FormEvent, type ReactNode } from "react";
import { ArrowRight, Clapperboard, GraduationCap, Play, Sparkles, WandSparkles } from "lucide-react";
import "./studio-home.css";

interface HomeProps {
  returning: boolean;
  progress: { started: boolean; completed: boolean; finished: number; total: number };
  onTutorial: () => void;
  onShot: () => void;
  onCreate: () => void;
  onQuickAutopilot?: (brief: string, shape: string, length: number) => unknown;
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
  onQuickAutopilot,
  quickDisabled,
  quickBusy,
  children,
}: HomeProps) {
  const [quickBrief, setQuickBrief] = useState("");
  const [quickShape, setQuickShape] = useState("landscape");
  const [quickLength, setQuickLength] = useState(15);
  const inProgress = progress.started && !progress.completed;
  const tutorialAction = progress.completed ? "Open tutorial" : inProgress ? "Resume tutorial" : "Start tutorial";

  async function submitQuick(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleaned = quickBrief.trim();
    if (!cleaned || !onQuickAutopilot || quickDisabled || quickBusy) return;
    const created = await onQuickAutopilot(cleaned, quickShape, quickLength);
    if (created) setQuickBrief("");
  }

  const quickAutopilot = onQuickAutopilot ? (
    <form className="panel quick-autopilot-bar" onSubmit={submitQuick} aria-label="Quick Autopilot">
      <div className="quick-autopilot-copy">
        <strong><Sparkles size={16} aria-hidden="true" /> Quick Autopilot</strong>
        <span>Type an idea and let Studio plan scenes, render photos &amp; clips, and export an MP4 automatically.</span>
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
        </select>
        <button
          type="submit"
          className="button primary"
          disabled={quickDisabled || quickBusy || !quickBrief.trim()}
        >
          {quickBusy ? "Starting…" : "Make video"}
          <ArrowRight size={15} aria-hidden="true" />
        </button>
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

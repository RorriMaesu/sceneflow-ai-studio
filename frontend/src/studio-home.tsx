import type { ReactNode } from "react";
import { ArrowRight, Clapperboard, GraduationCap, Play, WandSparkles } from "lucide-react";
import "./studio-home.css";

interface HomeProps {
  returning: boolean;
  progress: { started: boolean; completed: boolean; finished: number; total: number };
  onTutorial: () => void;
  onShot: () => void;
  onCreate: () => void;
  children: ReactNode;
}

export function StudioHome({ returning, progress, onTutorial, onShot, onCreate, children }: HomeProps) {
  const inProgress = progress.started && !progress.completed;
  const tutorialAction = progress.completed ? "Open tutorial" : inProgress ? "Resume tutorial" : "Start tutorial";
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
    {returning ? <>{children}{startingPoints}</> : <>{startingPoints}{children}</>}
  </div>;
}

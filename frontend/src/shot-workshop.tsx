import { useState } from "react";
import { ArrowRight, Check, Clapperboard, X } from "lucide-react";

const actions = [
  { label: "Arrive", text: "A passenger train rolls into the station and slows beside the platform." },
  { label: "Depart", text: "A passenger train pulls away from the platform and gathers speed." },
];
const framings = [
  { label: "Wide shot", text: "Wide shot from the platform, with the station roof and tracks in frame.", image: "arrival-wide.jpg" },
  { label: "Close shot", text: "Close shot from the platform, with the train windows filling the frame.", image: "arrival-close.jpg" },
];
const light = "The camera stays still in the warm station light.";

export function ShotWorkshop({ hasDraft, disabled, onApply }: { hasDraft: boolean; disabled: boolean; onApply: (value: string) => void }) {
  const [open, setOpen] = useState(false);
  const [action, setAction] = useState<number | null>(null);
  const [framing, setFraming] = useState<number | null>(null);
  const frame = framings[framing ?? 0];
  const parts = [action === null ? "" : actions[action].text, framing === null ? "" : frame.text];
  if (action !== null && framing !== null) parts.push(light);
  const description = parts.filter(Boolean).join(" ");
  return <section className="panel shot-panel shot-workshop" aria-labelledby="shot-workshop-title">
    <figure className="shot-workshop-frame">
      <img src={import.meta.env.BASE_URL + "tutorial/" + frame.image} alt={framing === 1 ? "Close framing of the train at Meridian Station" : "Wide framing of the train and platform at Meridian Station"}/>
      <figcaption>Framing reference <span>{frame.label}</span></figcaption>
    </figure>
    <div className="shot-workshop-body">
      <h2 id="shot-workshop-title"><Clapperboard size={18} aria-hidden="true"/>Prompt workshop</h2>
      <p>Direct a train at Meridian Station. Choose what moves and what the camera sees.</p>
      <button className="button" type="button" aria-expanded={open} aria-controls="shot-workshop-controls" onClick={() => setOpen(!open)}>
        {open ? "Close workshop" : "Try the prompt workshop"}{open ? <X size={15}/> : <ArrowRight size={15}/>}
      </button>
      <div id="shot-workshop-controls" className="shot-workshop-controls" hidden={!open}>
        <fieldset><legend>What does the train do?</legend>
          <div className="shot-options">{actions.map((item, i) => <button type="button" key={item.label} aria-pressed={action === i} onClick={() => setAction(i)}>{item.label}</button>)}</div>
        </fieldset>
        <fieldset><legend>What fills the frame?</legend>
          <div className="shot-options">{framings.map((item, i) => <button type="button" key={item.label} aria-pressed={framing === i} onClick={() => setFraming(i)}>{item.label}</button>)}</div>
        </fieldset>
        <div className="shot-workshop-output"><strong>Your practice description</strong><p aria-live="polite">{description || "Choose an action and a framing to build your description."}</p></div>
        <button type="button" className="button" disabled={disabled || action === null || framing === null} onClick={() => { onApply(description); setOpen(false); }}>
          <Check size={15}/>{hasDraft ? "Replace my description" : "Use this description"}
        </button>
      </div>
    </div>
  </section>;
}

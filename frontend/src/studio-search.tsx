import { useEffect, useRef, useState } from "react";
import { ArrowRight, Folder, Search, type LucideIcon } from "lucide-react";
import type { Project } from "./types";
import { PAGE_NAMES } from "./flow";

interface SearchProps {
  projects: Project[];
  productions:{id:string;title:string}[];
  openProduction:(id:string)=>void;
  tools: [string, LucideIcon, string][];
  choose: (project: string) => void;
  go: (page: string) => void;
  close: () => void;
}

export function StudioSearch({ projects, productions, openProduction, tools, choose, go, close }: SearchProps) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const needle = query.trim().toLowerCase();
  const matches = [
    ...productions.map(p=>({key:"show-"+p.id,title:p.title,Icon:Folder,open:()=>openProduction(p.id)})),
    ...projects.map(p => ({ key: "project-" + p.id, title: p.title, Icon: Folder, open: () => choose(p.id) })),
    ...tools.map(([name, Icon]) => ({ key: "tool-" + name, title: PAGE_NAMES[name] || name, Icon, open: () => go(name) })),
  ].filter(item => item.title.toLowerCase().includes(needle));
  const index = Math.min(selected, matches.length - 1);
  const current = matches[index];
  useEffect(() => {
    list.current?.children[index]?.scrollIntoView({ block: "nearest" });
  }, [index, query]);
  function open(item: typeof current) {
    if (item) { item.open(); close(); }
  }
  return <div className="modal-backdrop" onClick={close}>
    <section className="command-modal" role="dialog" aria-modal="true" aria-label="Search Studio" onClick={e => e.stopPropagation()}>
      <div className="command-input">
        <Search size={19} aria-hidden="true" />
        <input role="combobox" aria-label="Search projects and Studio tools" aria-autocomplete="list"
          aria-expanded={true} aria-controls="studio-search-results" data-dialog-start
          aria-activedescendant={current ? "search-option-" + current.key : undefined}
          placeholder="Search projects and Studio tools" value={query}
          onChange={e => { setQuery(e.target.value); setSelected(0); }}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Enter") { e.preventDefault(); open(current); }
            if (matches.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
              e.preventDefault();
              setSelected((index + (e.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length);
            }
          }} />
        <button type="button" className="search-close" aria-label="Close search" onClick={close}>Esc</button>
      </div>
      <div role="listbox" aria-label="Search results" id="studio-search-results" className="search-results" ref={list}>
        {matches.map(({key, title, Icon}, i) => <div role="option" key={key} id={"search-option-" + key}
          aria-selected={i === index} onClick={() => open(matches[i])}>
          <Icon size={17} aria-hidden="true"/><span>{title}</span><ArrowRight size={14} aria-hidden="true"/>
        </div>)}
      </div>
      {!matches.length && <p className="search-empty" role="status">No matches for “{query.trim()}”. Try a project name or Studio tool.</p>}
    </section>
  </div>;
}

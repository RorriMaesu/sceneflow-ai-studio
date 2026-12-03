import {useEffect,useState} from "react";
import {PAGE_NAMES,STEPS} from "./flow";
import {readPreference,writePreference} from "./browser-preferences";

export const TUTORIAL_PAGE="Interactive tutorial";
export const FIRST_SHOT_PAGE="First AI shot";
const projectSteps=new Set<string>([...STEPS.map(([name])=>name),"AI Director"]);
export const lastProjectStep=(id:string)=>{
  const page=readPreference("sceneflow.step."+id)||"";
  return projectSteps.has(page)?page:"Storyboard";
};
function current(){
  const fragment=location.hash.slice(1);
  if(fragment==="tutorial")return {page:TUTORIAL_PAGE,id:""};
  if(fragment==="first-shot")return {page:FIRST_SHOT_PAGE,id:""};
  const params=new URLSearchParams(fragment);
  const name=params.get("page")||"Overview";
  return {page:Object.hasOwn(PAGE_NAMES,name)?name:"Overview",id:params.get("project")||""};
}
export function useStudioPage(){
  const [route,setRoute]=useState(current);
  useEffect(()=>{
    const sync=()=>setRoute(current());
    window.addEventListener("popstate",sync);
    window.addEventListener("hashchange",sync);
    return ()=>{window.removeEventListener("popstate",sync);window.removeEventListener("hashchange",sync);};
  },[]);
  useEffect(()=>{
    if(route.id&&projectSteps.has(route.page)){
      writePreference("sceneflow.project",route.id);
      writePreference("sceneflow.step."+route.id,route.page);
    }
  },[route.id,route.page]);
  function setPage(page:string,id=route.id||readPreference("sceneflow.project")||""){
    const guide=page===TUTORIAL_PAGE||page===FIRST_SHOT_PAGE;
    const params=new URLSearchParams({page});
    if(id&&projectSteps.has(page))params.set("project",id);
    const hash=guide?(page===TUTORIAL_PAGE?"tutorial":"first-shot"):page==="Overview"?"":params.toString();
    if(hash!==location.hash.slice(1)){
      history.pushState({studioNavigation:true},"",location.pathname+location.search+(hash?"#"+hash:""));
    }
    setRoute(current());
  }
  function closeTutorial(){
    if(history.state?.studioNavigation)history.back();
    else setPage("Overview");
  }
  return {page:route.page,routeProject:route.id,setPage,closeTutorial};
}

"""Optional local vision review. Scores are advisory, not calibrated probabilities."""
from contextlib import suppress
import asyncio
import base64
import copy
import hashlib
import io
import json

import httpx
from PIL import Image,ImageChops,ImageStat
from pydantic import BaseModel,ConfigDict,Field

from .config import ROOT
from .director import model_details,prepare_gpu,structured,unload
from .media import asset_path,executable,run_tool,verify
from .store import db,encode,now,uid


class Issue(BaseModel):
    model_config=ConfigDict(extra='forbid')
    description:str=Field(max_length=1000)
    severity:str=Field(pattern='^(low|medium|high)$')


class Review(BaseModel):
    model_config=ConfigDict(extra='forbid')
    overall_score:float=Field(ge=0,le=1)
    prompt_adherence:float=Field(ge=0,le=1)
    visual_quality:float=Field(ge=0,le=1)
    character_consistency:float=Field(ge=0,le=1)
    motion_consistency:float|None=Field(default=None,ge=0,le=1)
    issues:list[Issue]=Field(max_length=12)
    recommendation:str=Field(pattern='^(accept|review|regenerate)$')
    confidence:str=Field(pattern='^(low|moderate|high)$')
    explanation:str=Field(max_length=2000)


def samples(asset):
    path=asset_path(asset['id']);metadata=verify(path,asset['kind']);frames=[]
    if asset['kind']=='image':
        with Image.open(path) as image:frames.append(image.convert('RGB').copy())
    else:
        duration=metadata['duration']
        root=ROOT/'temp'/('qa-'+asset['id']+'-'+uid());root.mkdir(parents=True,exist_ok=True)
        last=max(0,duration-1/max(1,metadata['fps']))
        times=[last*i/6 for i in range(7)]
        for index,at in enumerate(times):
            target=root/f'{index}.png'
            run_tool([executable('ffmpeg'),'-y','-v','error','-ss',str(at),'-i',str(path),'-frames:v','1','-vf','scale=512:512:force_original_aspect_ratio=decrease',str(target)])
            with Image.open(target) as image:frames.append(image.convert('RGB').copy())
            target.unlink(missing_ok=True)
        root.rmdir()
    means=[];encoded=[];differences=[]
    for frame in frames:
        frame.thumbnail((512,512));means.append(sum(ImageStat.Stat(frame).mean)/3)
        buffer=io.BytesIO();frame.save(buffer,format='JPEG',quality=85);encoded.append(base64.b64encode(buffer.getvalue()).decode())
    for a,b in zip(frames,frames[1:]):
        differences.append(sum(ImageStat.Stat(ImageChops.difference(a,b.resize(a.size))).mean)/3)
    technical={'decoded':True,'metadata':metadata,'sample_count':len(frames),'sample_times':times if asset['kind']!='image' else [0],'mean_sample_luminance':means,'sample_differences':differences,'dark_samples':sum(m<2 for m in means),'nearly_identical_samples':bool(differences and max(differences)<.3),'abrupt_sample_changes':sum(d>55 for d in differences),'limits':'Seven evenly spaced video samples provide partial visual evidence. Dark, unchanged or abrupt samples can be intentional; these measurements do not certify full motion, all flicker, identity or sound.'}
    return encoded,technical


def technical_visual_check(asset):
    """Zero-VRAM CPU check for black frames, static/frozen video motion, or abrupt flash glitches."""
    try:
        _,technical=samples(asset)
    except Exception:
        return None
    issues=[]
    if technical['dark_samples']>=max(1,technical['sample_count']//2):
        issues.append({'code':'dark_frames','severity':'high','description':f"{technical['dark_samples']} of {technical['sample_count']} sampled frames are near-black."})
    diffs=technical.get('sample_differences') or []
    if asset['kind']=='video':
        if diffs and max(diffs)<0.8:
            issues.append({'code':'frozen_motion','severity':'high','description':f"Video motion appears static or frozen (max frame difference {max(diffs):.2f})."})
        if technical.get('abrupt_sample_changes',0)>=3:
            issues.append({'code':'abrupt_glitches','severity':'medium','description':f"Detected {technical['abrupt_sample_changes']} abrupt visual jumps across sampled frames."})
    return {
        'passed':not any(i['severity']=='high' for i in issues),
        'dark_samples':technical['dark_samples'],
        'max_frame_diff':round(max(diffs),3) if diffs else None,
        'abrupt_sample_changes':technical['abrupt_sample_changes'],
        'issues':issues,
    }


async def queue_review(asset_id,model=None,automatic=False):
    from .model_selection import resolve_qa_model
    from .production import pause,queue_snapshot
    asset=db.one('SELECT * FROM assets WHERE id=?',(asset_id,))
    if not asset or asset['kind'] not in ['image','video']:raise ValueError('Choose a scene still or video for visual review.')
    project=db.project(asset['project_id']);model=model or project['settings'].get('qa_model')
    if not model or model=='auto':
        from .director import llm_models
        models=await llm_models()
        model,details=await resolve_qa_model('auto',models=models)
    else:
        details=await model_details(model)
        if 'vision' not in details['capabilities']:raise ValueError('The selected QA model does not advertise vision support.')
    scene=db.scene(asset['scene_id']);generation=db.one('SELECT snapshot FROM jobs WHERE id=?',(asset['job_id'],)) if asset['job_id'] else None
    frozen=json.loads(generation['snapshot']) if generation else {}
    snapshot={'project_id':project['id'],'scene_id':scene['id'],'scene_title':scene['title'],'asset_id':asset_id,'asset_kind':asset['kind'],'asset_sha256':asset['sha256'],'model':model,'model_size':details.get('size'),'generation_job_id':asset['job_id'],'allow_actions':automatic,'scene_revision_id':json.loads(asset['metadata']).get('scene_revision_id',scene['revision_id']),'scene_brief':frozen.get('scene_brief',scene['body'].get('summary','')),'image_prompt':frozen.get('image_prompt',scene['body'].get('image_prompt','')),'video_prompt':frozen.get('video_prompt',scene['body'].get('video_prompt','')),'qa_policy':{k:copy.deepcopy(project['settings'].get(k)) for k in ['qa_rubric','qa_threshold','qa_regenerate','max_retries']}}
    from .continuity import owned_references
    reference_ids=frozen.get('reference_asset_ids',project['settings'].get('reference_asset_ids',[]))
    snapshot.update(reference_assets=owned_references(db,project['id'],reference_ids),visual_rules=frozen.get('visual_rules',project['settings'].get('visual_rules','')))
    asset_meta=json.loads(asset['metadata']) if isinstance(asset['metadata'],str) else dict(asset['metadata'])
    if 'qa_error' in asset_meta:
        asset_meta.pop('qa_error',None)
        db.execute('UPDATE assets SET metadata=? WHERE id=?',(encode(asset_meta),asset_id))
    return queue_snapshot('qa',snapshot,automatic=automatic,force=not automatic,priority=0 if automatic else -20)


def threshold(policy):
    value=policy.get('qa_threshold')
    return float(value) if value is not None else {'lenient':.5,'balanced':.7,'strict':.85}.get(policy.get('qa_rubric'),.7)


def consistent_review(result,policy):
    result=copy.deepcopy(result);issues=result.get('issues',[]);recommendation=result['recommendation']
    conflict=(recommendation=='regenerate' and (result['overall_score']>=threshold(policy) or not any(i['severity'] in ['medium','high'] for i in issues)))
    conflict=conflict or (recommendation=='accept' and (result['overall_score']<threshold(policy) or any(i['severity']=='high' for i in issues) or result.get('confidence')=='low' or any(result.get(k,1)<.5 for k in ['prompt_adherence','visual_quality','character_consistency'])))
    if conflict:
        result['raw_recommendation']=recommendation;result['recommendation']='review';result['consistency_note']='The recommendation conflicts with its scores, confidence or actionable issues. Human review is required.'
    return result


def retry_allowed(store,job,snapshot,score):
    policy=snapshot['qa_policy']
    if not policy.get('qa_regenerate'):return False
    original=json.loads(job['snapshot']);kind=job['kind'];value=policy.get('max_retries');limit=min(2,max(0,int(2 if value is None else value)))
    attempts=[j for j in store.jobs(job['project_id']) if j['scene_id']==job['scene_id'] and j['kind']==kind and j['snapshot'].get('quality_retry') and j['snapshot'].get('scene_revision_id')==original.get('scene_revision_id')]
    if len(attempts)>=limit:return False
    prior=store.all('SELECT q.body FROM qa q JOIN assets a ON a.id=q.asset_id WHERE a.scene_id=? AND a.kind=?',(job['scene_id'],kind))
    previous=[json.loads(r['body'])['overall_score'] for r in prior if json.loads(r['body']).get('asset_id')!=snapshot['asset_id'] and json.loads(r['body']).get('scene_revision_id')==snapshot['scene_revision_id']]
    if attempts and previous and score<=max(previous):return False
    return True


async def settle_stage(
    scene,
    project,
    kind,
    scene_revision_id,
    *,
    current_asset=None,
    current_qa_job=None,
    current_result=None,
    current_generation=None,
    current_snapshot=None,
):
    from .autopilot import set_run_reason
    from .production import (
        Dispatcher,
        pause,
        queue_snapshot,
        snapshot_is_current,
        supersede_pending,
        supersede_sibling_candidates,
    )

    qa_mode=project['settings'].get('qa_'+kind+'_mode','every')
    selected=scene['selected_image_id' if kind=='image' else 'selected_video_id']
    chosen=db.one('SELECT * FROM assets WHERE id=?',(selected,)) if selected else None
    if chosen and chosen['approval_source']=='user':return

    current_qa_id=(current_qa_job or {}).get('id')
    pending_gen=db.all(
        "SELECT id FROM jobs WHERE scene_id=? AND kind=? AND json_extract(snapshot,'$.scene_revision_id')=? "
        "AND status IN ('queued','running','submitted','reconciling')",
        (scene['id'],kind,scene_revision_id),
    )
    pending_qa=[
        row for row in db.all(
            "SELECT j.id FROM jobs j JOIN assets a ON a.id=json_extract(j.snapshot,'$.asset_id') "
            "WHERE j.scene_id=? AND j.kind='qa' AND a.kind=? "
            "AND json_extract(j.snapshot,'$.scene_revision_id')=? AND json_extract(j.snapshot,'$.allow_actions')=1 "
            "AND j.status IN ('queued','running','submitted','reconciling')",
            (scene['id'],kind,scene_revision_id),
        )
        if row['id']!=current_qa_id
    ]
    if qa_mode=='every' and (pending_gen or pending_qa):
        return

    default_policy={k:copy.deepcopy(project['settings'].get(k)) for k in ['qa_rubric','qa_threshold','qa_regenerate','max_retries']}
    current_policy=(current_snapshot or {}).get('qa_policy') or default_policy
    current_accepted=bool(
        current_result
        and current_result['recommendation']=='accept'
        and current_result['overall_score']>=threshold(current_policy)
    )

    if kind=='image' and qa_mode=='selected' and not current_accepted and not chosen:
        reviewed_ids={
            r['asset_id'] for r in db.all(
                "SELECT q.asset_id FROM qa q JOIN assets a ON a.id=q.asset_id WHERE a.scene_id=? AND a.kind='image'",
                (scene['id'],),
            )
        }
        if current_asset:reviewed_ids.add(current_asset['id'])
        pending_qa_assets={
            json.loads(r['snapshot']).get('asset_id')
            for r in db.all(
                "SELECT snapshot FROM jobs WHERE scene_id=? AND kind='qa' AND status IN ('queued','running','submitted','reconciling')",
                (scene['id'],),
            )
        }
        candidates=sorted(
            (
                a for a in scene['assets']
                if a['kind']=='image'
                and a['metadata'].get('scene_revision_id')==scene_revision_id
                and a['id'] not in reviewed_ids
                and a['id'] not in pending_qa_assets
                and not a['metadata'].get('qa_error')
                and not a['metadata'].get('edit_operation')
            ),
            key=lambda a:a['created'],
        )
        for next_cand in candidates:
            try:
                await queue_review(next_cand['id'],automatic=True)
                return
            except Exception as error:
                meta=dict(next_cand['metadata'])
                meta['qa_error']='Visual QA is unavailable: '+str(error)[:400]+'. Manual approval remains available.'
                db.execute('UPDATE assets SET metadata=? WHERE id=?',(encode(meta),next_cand['id']))
                db.event('qa.unavailable',{'project_id':project['id'],'asset_id':next_cand['id']})
        if pending_gen or pending_qa:
            return

    latest_reviews={}
    for row in db.all(
        'SELECT q.asset_id,q.body FROM qa q JOIN assets a ON a.id=q.asset_id '
        'WHERE a.scene_id=? AND a.kind=? ORDER BY q.created DESC',
        (scene['id'],kind),
    ):
        if row['asset_id'] in latest_reviews:continue
        body=json.loads(row['body'])
        if body.get('scene_revision_id')==scene_revision_id:
            latest_reviews[row['asset_id']]=consistent_review(body,default_policy)
    if current_asset and current_result is not None:
        latest_reviews[current_asset['id']]=current_result

    accepted_candidates=[]
    for asset_id,review in latest_reviews.items():
        policy=current_policy if (current_asset and asset_id==current_asset['id']) else default_policy
        if review.get('recommendation')!='accept' or review.get('overall_score',0)<threshold(policy):
            continue
        cand=current_asset if (current_asset and asset_id==current_asset['id']) else db.one('SELECT * FROM assets WHERE id=?',(asset_id,))
        if not cand or cand['approval_source']=='user':
            continue
        gen=(current_generation if (current_asset and asset_id==current_asset['id'] and current_generation)
             else db.one("SELECT * FROM jobs WHERE id=? AND status='completed'",(cand['job_id'],)) if cand['job_id'] else None)
        if not gen or not snapshot_is_current(json.loads(gen['snapshot']),scene,project,gen['kind']):
            continue
        accepted_candidates.append((review['overall_score'],-(cand['created'] or 0),cand,gen))

    if accepted_candidates:
        best_score,_,best_asset,best_gen=max(accepted_candidates,key=lambda item:(item[0],item[1]))
        if chosen and chosen['id']!=best_asset['id']:
            previous=db.one('SELECT body FROM qa WHERE asset_id=? ORDER BY created DESC LIMIT 1',(chosen['id'],))
            if previous and json.loads(previous['body'])['overall_score']>=best_score:return
            if kind=='image' and db.one(
                "SELECT 1 FROM jobs WHERE scene_id=? AND kind='video' AND json_extract(snapshot,'$.source_asset_id')=? "
                "AND status IN ('queued','running','submitted','reconciling','completed') LIMIT 1",
                (scene['id'],chosen['id']),
            ):
                return
        await Dispatcher().finalize(best_gen,best_asset,quality_accepted=True)
        supersede_pending(scene['id'])
        supersede_sibling_candidates(scene['id'],kind,scene_revision_id,exclude_job_id=best_gen['id'])
        return

    review_to_act=current_result
    target_asset=current_asset
    target_gen=current_generation
    target_snap=current_snapshot
    if review_to_act is None and latest_reviews:
        for asset_id,review in latest_reviews.items():
            cand=db.one('SELECT * FROM assets WHERE id=?',(asset_id,))
            if cand:
                review_to_act=review;target_asset=cand
                target_gen=db.one('SELECT * FROM jobs WHERE id=?',(cand['job_id'],)) if cand['job_id'] else None
                target_snap={'asset_id':cand['id'],'scene_revision_id':scene_revision_id,'qa_policy':default_policy}
                break

    if (
        review_to_act
        and target_gen
        and target_snap
        and review_to_act.get('recommendation')=='regenerate'
        and review_to_act.get('overall_score',1)<threshold(target_snap['qa_policy'])
        and any(i['severity'] in ['medium','high'] for i in review_to_act.get('issues',[]))
        and not chosen
        and retry_allowed(db,target_gen,target_snap,review_to_act['overall_score'])
    ):
        frozen=json.loads(target_gen['snapshot']);frozen['quality_retry']=int(frozen.get('quality_retry',0))+1;frozen['seed']=(frozen['seed']+1009)%(2**63)
        queue_snapshot(target_gen['kind'],frozen,automatic=True,force=True)
        return

    if not chosen and target_asset:
        meta=json.loads(target_asset['metadata']) if isinstance(target_asset['metadata'],str) else dict(target_asset['metadata'])
        if not meta.get('qa_needs_review'):
            meta['qa_needs_review']=True
            meta['qa_review_reason']=(
                (review_to_act or {}).get('consistency_note')
                or (review_to_act or {}).get('explanation')
                or 'AI quality check requested human review.'
            )[:500]
            db.execute('UPDATE assets SET metadata=? WHERE id=?',(encode(meta),target_asset['id']))

    auto_approve=(project['mode']=='automatic' and project['settings'].get('auto_approve_'+kind+'s',True)) or (project['mode']=='hybrid' and not project['settings'].get('gates',{}).get(kind,True))
    if auto_approve:
        if project['settings'].get('failure_policy','continue')=='stop':
            pause(project['id'],True)
            set_run_reason(project['id'],f"AI quality check requested your review on {scene['title']}.")
        await Dispatcher().check_autopilot_settled(project['id'])


async def settle_stage_after_terminal(job):
    if not job.get('scene_id'):return
    snap=json.loads(job['snapshot']) if isinstance(job['snapshot'],str) else job['snapshot']
    scene=db.scene(job['scene_id']);project=db.project(job['project_id'])
    revision_id=snap.get('scene_revision_id')
    if not revision_id or scene['revision_id']!=revision_id:
        from .production import Dispatcher
        await Dispatcher().check_autopilot_settled(project['id'])
        return
    if job['kind']=='qa':
        asset=db.one('SELECT * FROM assets WHERE id=?',(snap.get('asset_id'),))
        kind=asset['kind'] if asset else 'image'
    elif job['kind'] in ('image','video'):
        kind=job['kind']
    else:
        return
    if project['settings'].get('qa_enabled') and project['settings'].get('qa_auto',True) and project['settings'].get('qa_'+kind+'_mode','every')!='off':
        await settle_stage(scene,project,kind,revision_id)
    else:
        from .production import Dispatcher
        await Dispatcher().check_autopilot_settled(project['id'])


async def apply_result(asset,qa_job,snapshot,result):
    from .production import Dispatcher,snapshot_is_current
    if not snapshot.get('allow_actions'):return
    result=consistent_review(result,snapshot['qa_policy'])
    project=db.project(asset['project_id']);scene=db.scene(asset['scene_id'])
    # An explicit approval always wins, including one made while QA was running.
    fresh=db.one('SELECT * FROM assets WHERE id=?',(asset['id'],))
    if fresh['approval_source']=='user':return
    generation=db.one('SELECT * FROM jobs WHERE id=?',(asset['job_id'],)) if asset['job_id'] else None
    if generation and not project['settings'].get('qa_enabled'):
        await Dispatcher().finalize(generation,asset);return
    if not generation or not snapshot_is_current(json.loads(generation['snapshot']),scene,project,generation['kind']):return
    selected=scene['selected_image_id' if asset['kind']=='image' else 'selected_video_id']
    chosen=db.one('SELECT * FROM assets WHERE id=?',(selected,)) if selected else None
    if chosen and chosen['approval_source']=='user':return
    await settle_stage(
        scene,
        project,
        asset['kind'],
        snapshot['scene_revision_id'],
        current_asset=asset,
        current_qa_job=qa_job,
        current_result=result,
        current_generation=generation,
        current_snapshot=snapshot,
    )


async def execute(job,snapshot):
    from .production import update_job
    asset=db.one('SELECT * FROM assets WHERE id=?',(snapshot['asset_id'],))
    if not asset:raise ValueError('The asset for QA no longer exists.')
    project=db.project(asset['project_id'])
    if snapshot.get('automatic') and not project['settings'].get('qa_enabled'):
        update_job(job['id'],'cancelled',error='Automatic visual QA was disabled before this request started.',finished=now())
        generation=db.one('SELECT * FROM jobs WHERE id=?',(asset['job_id'],))
        if generation:
            from .production import Dispatcher
            await Dispatcher().finalize(generation,asset)
        return
    path=asset_path(asset['id'])
    with path.open('rb') as file:
        if hashlib.file_digest(file,'sha256').hexdigest()!=snapshot['asset_sha256']:raise ValueError('The asset changed before visual QA.')
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        details=await model_details(snapshot['model'],client)
        if 'vision' not in details['capabilities']:raise ValueError('The selected model is not vision-capable. Manual approval is still available.')
        reason=await prepare_gpu(client,snapshot['model'])
        if reason:
            update_job(job['id'],'queued',error=reason);return
        update_job(job['id'],'running',started=now(),error=None)
        try:
            images,technical=await asyncio.to_thread(samples,asset)
            reference_images=[]
            for ref in snapshot.get('reference_assets',[]):
                row=db.one("SELECT * FROM assets WHERE id=? AND project_id=? AND kind='image'",(ref['id'],asset['project_id']))
                if not row or row['sha256']!=ref['sha256']:raise ValueError('A review reference changed ownership or hash.')
                reference_path=asset_path(ref['id'])
                with reference_path.open('rb') as file:
                    if hashlib.file_digest(file,'sha256').hexdigest()!=ref['sha256']:raise ValueError('A review reference changed on disk.')
                with Image.open(reference_path) as image:
                    image=image.convert('RGB');image.thumbnail((512,512));buffer=io.BytesIO();image.save(buffer,format='JPEG',quality=85);reference_images.append(base64.b64encode(buffer.getvalue()).decode())
            prompt='Evaluate the supplied actual images against the exact requested subjects, props, composition, lighting and style. Images begin with the approved reference images, followed by the candidate still or seven time-ordered video samples. Compare character face, silhouette, costume and colors to references. Identify which candidate frame or time supports each issue in its description. Score 0 means total failure, 0.5 means partial match, 1 means fully successful with no material defects. Scores are advisory, not calibrated probabilities. Video samples do not prove all motion or sound. Do not claim to hear audio. Accept a strong match without major issues; regenerate only for a low-scoring clear actionable failure. Use review for ambiguity. Scores and recommendation must agree.'
            creative={k:snapshot[k] for k in ['scene_brief','image_prompt','video_prompt']}
            reviewed=await structured(client,snapshot['model'],[{'role':'system','content':prompt},{'role':'user','content':encode({'requirements':creative,'kind':asset['kind'],'reference_count':len(reference_images),'sample_times':technical['sample_times'],'locked_visual_rules':snapshot.get('visual_rules',''),'rubric':snapshot['qa_policy'].get('qa_rubric') or 'balanced'}),'images':reference_images+images}],Review,{'temperature':.15,'num_predict':2000})
            result={**reviewed.model_dump(),'asset_id':asset['id'],'scene_revision_id':snapshot['scene_revision_id'],'qa_model':snapshot['model'],'technical_integrity':True,'technical':technical,'advisory':True}
            result['reference_assets']=snapshot.get('reference_assets',[])
            result=consistent_review(result,snapshot['qa_policy'])
            db.execute('INSERT INTO qa VALUES(?,?,?,?,?)',(uid(),asset['id'],snapshot['model'],encode(result),now()))
        finally:
            with suppress(Exception):
                await unload(client,snapshot['model'])
        update_job(job['id'],'completed',progress=1,finished=now(),error=None)
        await apply_result(asset,job,snapshot,result)
        db.event('qa.completed',{'project_id':asset['project_id'],'asset_id':asset['id']})

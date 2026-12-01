import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

from .test_foundation import connected
from studio import director, episode_workflow as wf, media, production, script_audio, script_planning
from studio.store import encode,now,uid


def new_episode(client,headers,**values):
    body={'title':'The pilot','premise':'An engineer finds a signal.','request_id':uid(),
          'target_seconds':1200,'sequence_seconds':120,**values}
    reply=client.post('/api/episode-workflows',json=body,headers=headers)
    assert reply.status_code==200,reply.text
    ids=reply.json()
    return body,ids,f"/api/productions/{ids['production_id']}/episodes/{ids['episode_id']}/workflow"


def test_episode_reviews_exact_changed_prop_before_approving_or_rendering(connected):
    client,headers,store=connected
    _,_,url=new_episode(client,headers,target_seconds=30,sequence_seconds=30)
    run=client.post(url+'/approve',headers=headers,json={'revision':1}).json()
    project=run['sequences'][0]['project_id']
    shot=store.add_scene(project,'The key turns')
    memory='/api/projects/'+project+'/story-memory'
    attach=memory+'/shots/'+shot['id']
    prop={'revision':0,'kind':'prop','name':'Station key','description':'Copper teeth'}
    fact=client.post(memory+'/facts',headers=headers,json=prop).json()
    client.post(attach,headers=headers,json={'revision':0,'fact_ids':[fact['id']]}).raise_for_status()
    prop.update(id=fact['id'],revision=1,description='Silver teeth')
    client.post(memory+'/facts',headers=headers,json=prop).raise_for_status()
    sequence=client.get(url,headers=headers).json()['sequences'][0]
    assert sequence['next_action']=='review_sources' and sequence['source_review']=={
        'scene_id':shot['id'],'shot':'The key turns','source':'Station key'}
    for action in ('approve_shots','produce'):
        reply=client.post(url+'/advance',headers=headers,json={'action':action,'revision':run['revision'],
                          'project_id':project,'shot_signature':sequence['shot_signature']})
        assert reply.status_code==409 and not store.jobs(project)
    before=client.get(attach,headers=headers).json()
    [change]=before['changes']
    assert change['from_revision']==1 and change['to_revision']==2
    assert 'Copper teeth' in change['before'] and 'Silver teeth' in change['after']
    prop.update(revision=2,description='Steel teeth')
    client.post(memory+'/facts',headers=headers,json=prop).raise_for_status()
    request={'revision':1,'fact_ids':[fact['id']],'reviewed_signature':before['current_signature']}
    assert client.post(attach,headers=headers,json=request).status_code==409
    current=client.get(attach,headers=headers).json()
    request['reviewed_signature']=current['current_signature']
    client.post(attach,headers=headers,json=request).raise_for_status()
    assert client.get(url,headers=headers).json()['sequences'][0]['next_action']=='approve_shots'
    assert client.get(attach,headers=headers).json()['changes']==[]


def test_episode_plan_allocation_is_atomic_reversible_and_preserves_existing_work(connected):
    client,headers,store=connected
    body,ids,url=new_episode(client,headers)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(x==ids for x in pool.map(lambda _:wf.create(wf.Create(**body)),range(2)))
    assert client.post('/api/episode-workflows',headers=headers,json={**body,'title':'Other'}).status_code==409
    draft=client.get(url,headers=headers).json()
    assert draft['actual_seconds']==0 and not draft['ready'] and not draft['approved']
    assert [s['target_seconds'] for s in draft['sequences']]==[120]*10
    assert sum(bool(s['project_id']) for s in draft['sequences'])==1
    assert not store.jobs()
    beats=[{'title':f'Act {i}','beat':f'The crew encounters obstacle {i}.'} for i in range(10)]
    saved=client.post(url+'/plan',headers=headers,json={'revision':1,'target_seconds':1200,'sequence_seconds':120,'beats':beats}).json()
    ready=client.post(url+'/approve',headers=headers,json={'revision':saved['revision']}).json()
    assert ready['approved'] and all(s['next_action']=='plan_shots' for s in ready['sequences'])
    projects=[s['project_id'] for s in ready['sequences']]
    assert len(set(projects))==10
    repeated=client.post(url+'/approve',headers=headers,json={'revision':saved['revision']}).json()
    assert [s['project_id'] for s in repeated['sequences']]==projects
    assert not store.jobs() and not store.all('SELECT id FROM scenes')
    timing=store.project(projects[3])['settings']['episode_timing']
    assert timing['beat']==beats[3]['beat'] and timing['target_seconds']==120


def test_use_default_plan_on_existing_episode_creates_workspaces_once(connected):
    client,headers,store=connected
    series=client.post('/api/productions',headers=headers,json={'title':'Existing series','purpose':'series'}).json()
    series=client.post(f"/api/productions/{series['id']}/episodes",headers=headers,json={'title':'Already outlined','number':1}).json()
    episode=series['episodes'][0]
    url=f"/api/productions/{series['id']}/episodes/{episode['id']}/workflow"
    initial=client.get(url,headers=headers).json()
    assert initial['revision']==initial['plan_revision']==0
    approved=client.post(url+'/approve',headers=headers,json={'revision':0}).json()
    assert approved['approved'] and len(approved['sequences'])==10
    repeated=client.post(url+'/approve',headers=headers,json={'revision':0}).json()
    assert [s['project_id'] for s in approved['sequences']]==[s['project_id'] for s in repeated['sequences']]
    assert not store.jobs()


def test_pause_preserves_beat_draft_and_newer_edits_require_review(connected):
    client,headers,_=connected
    _,_,url=new_episode(client,headers,target_seconds=15,sequence_seconds=15)
    payload={'revision':1,'plan_revision':1,'target_seconds':15,'sequence_seconds':15,'beats':[{'title':'Signal','beat':'They listen.'}]}
    held=client.post(url+'/pause',headers=headers,json={'revision':1}).json()
    assert held['revision']==2 and held['plan_revision']==1
    saved=client.post(url+'/plan',headers=headers,json=payload).json()
    assert saved['revision']==saved['plan_revision']==3 and saved['paused']
    assert client.post(url+'/plan',headers=headers,json=payload).status_code==409
    resumed=client.post(url+'/resume',headers=headers,json={'revision':3}).json()
    assert resumed['plan_revision']==3 and resumed['revision']==4
    merged=client.post(url+'/plan',headers=headers,json={**payload,'plan_revision':3,'style':'Ink'}).json()
    assert merged['style']=='Ink' and merged['plan_revision']==5 and not merged['paused']


def test_lost_episode_receipt_retains_original_and_season_numbers(connected):
    client,headers,store=connected
    _,series,_=new_episode(client,headers)
    body,original,url=new_episode(client,headers,production_id=series['production_id'],season=3)
    def receipt(key):
        return client.get('/api/episode-workflows/requests/'+key,headers=headers).json()
    assert receipt('never-submitted')=={'created':False}
    assert receipt(body['request_id'])=={**original,'created':True,'title':body['title'],'season':3,'number':1}
    assert client.get(url,headers=headers).json()['season']==3
    assert client.post('/api/episode-workflows',headers=headers,json=body).json()==original
    assert client.post('/api/episode-workflows',headers=headers,json={**body,'season':4}).status_code==409
    assert len(store.all('SELECT id FROM production_episodes WHERE production_id=?',(series['production_id'],)))==2
    _,_,more=new_episode(client,headers,production_id=series['production_id'],season=3)
    assert client.get(more,headers=headers).json()['number']==2


def test_sequence_queues_once_and_pauses_without_disturbing_sibling_episodes(connected):
    client,headers,store=connected
    _,ids,url=new_episode(client,headers,target_seconds=120)
    _,_,other=new_episode(client,headers,production_id=ids['production_id'],target_seconds=80)
    run=client.post(url+'/approve',headers=headers,json={'revision':1}).json()
    sibling=client.post(other+'/approve',headers=headers,json={'revision':1}).json()['sequences'][0]['project_id']
    seq=run['sequences'][0]['project_id']; rev=run['revision']
    request={'revision':rev,'project_id':seq,'action':'plan_shots','model':'local-text'}
    assert client.post(url+'/advance',headers=headers,json={**request,'project_id':sibling}).status_code==422
    with ThreadPoolExecutor(max_workers=2) as pool:
        states=list(pool.map(lambda _:wf.advance(ids['production_id'],ids['episode_id'],wf.Advance(**request)),range(2)))
    assert len(store.jobs(seq))==1 and len({s['sequences'][0]['job_id'] for s in states})==1
    job=store.jobs(seq)[0]
    assert job['kind']=='plan' and job['snapshot']['scene_count']==30 and job['snapshot']['auto_apply'] is False
    held=client.post(url+'/pause',headers=headers,json={'revision':rev}).json()
    assert held['paused'] and wf.job_held(store,job,job['snapshot'])
    assert not wf.job_held(store,{'project_id':sibling,'kind':'plan'},{})
    assert client.post(url+'/advance',headers=headers,json={**request,'revision':held['revision']}).status_code==409
    resumed=client.post(url+'/resume',headers=headers,json={'revision':held['revision']}).json()
    assert not resumed['paused'] and not wf.job_held(store,job,job['snapshot']) and len(store.jobs(seq))==1
    proposal=director.add_proposal(store.project(seq),job['id'],'plan',{'scenes':[]},job['snapshot'])
    store.execute("UPDATE jobs SET status='completed' WHERE id=?",(job['id'],))
    review=client.get(url,headers=headers).json()['sequences'][0]
    assert review['next_action']=='review_shots' and review['proposal_id']==proposal
    store.add_scene(seq,'Manual change')
    assert client.get(url,headers=headers).json()['sequences'][0]['next_action']=='approve_shots'


def test_render_requires_reviewed_camera_plan_and_never_counts_a_budget_as_footage(connected,monkeypatch,tmp_path):
    from studio import adapters
    client,headers,store=connected
    _,_,url=new_episode(client,headers,target_seconds=30,sequence_seconds=30)
    run=client.post(url+'/approve',headers=headers,json={'revision':1}).json()
    seq=run['sequences'][0]['project_id']; rev=run['revision']
    shot=store.add_scene(seq,'The signal',{'summary':'A light flashes','video_prompt':'Follow its moving light','image_prompt':'A receiver on a desk'})
    before=client.get(url,headers=headers).json()['sequences'][0]
    assert before['next_action']=='approve_shots' and before['actual_seconds'] is None
    assert 'shots' not in before and 'Follow its moving light' not in json.dumps(before)
    detail=client.get(url+'/sequences/'+seq+'/shots',headers=headers).json()
    assert detail['shots'][0]['video_prompt']=='Follow its moving light' and detail['shot_signature']==before['shot_signature']
    call=lambda action,**kw:client.post(url+'/advance',headers=headers,json={'revision':rev,'project_id':seq,'action':action,**kw})
    assert call('produce').status_code==200 and not store.jobs(seq)
    assert call('approve_shots',shot_signature='stale').status_code==409
    approved=call('approve_shots',shot_signature=before['shot_signature']).json()['sequences'][0]
    assert approved['next_action']=='produce' and approved['scope']=='missing_stills'
    original=next(item for item in adapters.BUILTINS if item['id']=='qwen-image-21')
    graph=adapters.qwen_graph(adapters.DUMMY,'test')
    workflow={**original,'status':'ready','reasons':[],'graph':graph,'workflow_hash':adapters.graph_hash(graph)}
    store.execute('INSERT INTO workflow_registry VALUES(?,?,?)',(original['id'],encode(workflow),now()))
    assert call('produce').json()['sequences'][0]['next_action']=='activity'
    call('produce')
    jobs=store.jobs(seq)
    assert len(jobs)==1 and jobs[0]['kind']=='image' and jobs[0]['scene_id']==shot['id']
    store.execute("UPDATE jobs SET status='cancelled' WHERE id=?",(jobs[0]['id'],))
    store.update_scene(shot['id'],shot['revision'],body={'video_prompt':'Pan toward the clock instead'})
    assert client.get(url,headers=headers).json()['sequences'][0]['next_action']=='approve_shots'
    # Older full cuts and imports can already exist even before an episode review.
    monkeypatch.setattr(media,'ROOT',tmp_path)
    folder=tmp_path/'projects'/seq
    folder.mkdir(parents=True)
    (folder/'complete.mp4').write_bytes(b'completed export')
    store.execute('INSERT INTO assets(id,project_id,kind,path,metadata,created) VALUES(?,?,?,?,?,?)',
                  ('complete',seq,'export',f'projects/{seq}/complete.mp4',
                   encode({'timeline_revision':store.project(seq)['timeline']['revision'],'duration':12}),now()))
    out=client.get(url,headers=headers).json()
    assert out['actual_seconds']==12 and out['duration_delta_seconds']==-18 and out['ready']
    assert out['sequences'][0]['next_action']=='download'
    master=client.post(url+'/assemble',headers=headers,json={'revision':rev}).json()['master_job']
    assert master['status']=='queued'
    assert client.post(url+'/assemble',headers=headers,json={'revision':rev}).json()['master_job']['id']==master['id']
    assert len(store.all("SELECT id FROM jobs WHERE kind='master_export'"))==1
    store.execute("UPDATE jobs SET status='completed' WHERE id=?",(master['id'],))
    frozen=store.one('SELECT project_id,snapshot FROM jobs WHERE id=?',(master['id'],))
    store.execute('INSERT INTO assets(id,project_id,kind,path,metadata,created) VALUES(?,?,?,?,?,?)',
                  ('missing-master',frozen['project_id'],'export','projects/missing/master.mp4',
                   encode({'master_sequences':json.loads(frozen['snapshot'])['master_sequences']}),now()))
    replaced=client.post(url+'/assemble',headers=headers,json={'revision':rev}).json()
    assert not replaced['master_asset_id'] and replaced['master_job']['id']!=master['id']
    assert replaced['master_job']['status']=='queued'


def test_missing_sequence_requeues_saved_cut_once(connected,monkeypatch,tmp_path):
    client,headers,store=connected
    _,_,url=new_episode(client,headers,target_seconds=15,sequence_seconds=15)
    approved=client.post(url+'/approve',headers=headers,json={'revision':1}).json()
    project_id=approved['sequences'][0]['project_id']
    scene=store.add_scene(project_id,'Imported scene')
    monkeypatch.setattr(media,'ROOT',tmp_path)
    folder=tmp_path/'projects'/project_id
    folder.mkdir(parents=True)
    (folder/'take.mp4').write_bytes(b'source file')
    store.execute('INSERT INTO assets(id,project_id,scene_id,kind,path,metadata,created) VALUES(?,?,?,?,?,?,?)',
                  ('take',project_id,scene['id'],'video',f'projects/{project_id}/take.mp4',
                   encode({'duration':3,'provenance':'user_import'}),now()))
    store.execute("UPDATE scenes SET selected_video_id='take' WHERE id=?",(scene['id'],))
    cut=client.post(f'/api/projects/{project_id}/timeline/rebuild',headers=headers,json={}).json()
    request={'revision':approved['revision'],'project_id':project_id,'action':'export'}
    first=client.post(url+'/advance',headers=headers,json=request).json()['sequences'][0]['job_id']
    store.execute("UPDATE jobs SET status='completed' WHERE id=?",(first,))
    store.execute('INSERT INTO assets(id,project_id,kind,path,metadata,created) VALUES(?,?,?,?,?,?)',
                  ('gone',project_id,'export',f'projects/{project_id}/gone.mp4',encode({'duration':3,'timeline_revision':cut['revision']}),now()))
    state=client.get(url,headers=headers).json()
    assert not state['ready'] and state['actual_seconds']==0 and state['sequences'][0]['next_action']=='export'
    second=client.post(url+'/advance',headers=headers,json=request).json()['sequences'][0]['job_id']
    assert second and second!=first
    assert client.post(url+'/advance',headers=headers,json=request).json()['sequences'][0]['job_id']==second


def test_ai_beat_review_survives_pause_and_script_links_only_owned_shots(connected,monkeypatch):
    client,headers,store=connected
    _,_,url=new_episode(client,headers,target_seconds=20,sequence_seconds=10)
    req={'revision':1,'model':'test-model'}
    proposed=client.post(url+'/propose-beats',headers=headers,json=req).json()
    job=store.one('SELECT * FROM jobs WHERE id=?',(proposed['beat_job']['id'],))
    assert client.post(url+'/propose-beats',headers=headers,json=req).json()['beat_job']['id']==job['id']
    monkeypatch.setattr(director,'prepare_gpu',AsyncMock(return_value=None))
    monkeypatch.setattr(director,'unload',AsyncMock())
    beats=[{'title':'Discovery','beat':'A signal interrupts the test.'},{'title':'Reply','beat':'A second receiver answers.'}]
    monkeypatch.setattr(director,'structured',AsyncMock(return_value=wf.Outline(beats=beats)))
    asyncio.run(wf.execute_beats(job,json.loads(job['snapshot'])))
    assert client.get(url,headers=headers).json()['beat_proposal']['beats']==beats
    held=client.post(url+'/pause',headers=headers,json={'revision':1}).json()
    out=client.post(url+'/resume',headers=headers,json={'revision':held['revision']}).json()
    assert out['beat_proposal']['beats']==beats and not out['approved'] and not store.all('SELECT id FROM scenes')
    target=out['sequences'][0]['project_id']
    shot=store.add_scene(target,'Discovery')
    script_planning.migrate()
    def proposal(scene):
        key=uid();line={'speaker':'','text':'Listen.','scene_id':scene}
        store.execute('INSERT INTO script_proposals VALUES(?,?,?,?,?,?,?)',(key,target,'test',script_planning.signature(target),
                      encode({'characters':[],'lines':[line]}),'pending',now()))
        return client.post(f'/api/projects/{target}/script-drafts/{key}/apply',headers=headers,json={})
    assert proposal('foreign-shot').status_code==409 and not script_audio.view(target)['lines']
    line=proposal(shot['id']).json()['lines'][0]
    assert line['scene_id']==shot['id']
    endpoint=f"/api/projects/{target}/lines/{line['id']}"
    edit=client.patch(endpoint,headers=headers,json={'revision':line['revision'],'text':'Listen again.'}).json()
    assert edit['scene_id']==shot['id']
    unlinked=client.patch(endpoint,headers=headers,json={'revision':edit['revision'],'text':'Over the radio.','scene_id':None}).json()
    assert unlinked['scene_id'] is None

from io import BytesIO
import asyncio
import json

import httpx
from PIL import Image
import pytest

from studio import continuity, director, media, production, script_audio, story_memory
from studio.store import Conflict, Store
from .test_foundation import connected


def test_broken_key_carries_into_next_sequence_and_invalidates_only_affected_shots(connected,tmp_path):
    client,headers,store=connected
    def post(path,body):
        result=client.post('/api/'+path,json=body,headers=headers)
        assert result.status_code==200,result.text
        return result.json()

    show=post('productions',{'title':'The locksmith','purpose':'series'})
    prefix='productions/'+show['id']+'/episodes'
    ep=post(prefix,{'number':1,'title':'A locked door','summary':'The missing heir returns.'})['episodes'][0]
    seqs=post(prefix+'/'+ep['id']+'/sequences',{'title':'Morning after'})['episodes'][0]['sequences']
    first,next_project=[s['project_id'] for s in seqs]
    mem='projects/'+first+'/story-memory'
    next_mem='projects/'+next_project+'/story-memory'
    old_scene=store.add_scene(first,'Night at the door',{})
    close=store.add_scene(next_project,'Pieces in her hand',{'image_prompt':'She holds the pieces.','video_prompt':'She opens her hand.'})
    sky=store.add_scene(next_project,'Clouds',{'image_prompt':'Clouds above town.'})
    actor=script_audio.add_cast(first,'Mara','Vivian')
    line=script_audio.save_line(first,{'cast_id':actor['id'],'scene_id':old_scene['id'],'text':'It snapped in two.'})
    img=BytesIO()
    Image.new('RGB',(64,64),'silver').save(img,format='PNG')
    ref=client.post('/api/projects/'+first+'/references/import',headers=headers,files={'file':('key.png',img.getvalue(),'image/png')})
    assert ref.status_code==200,ref.text
    pic=ref.json()['asset_id']
    portrait=BytesIO()
    Image.new('RGB',(64,64),'red').save(portrait,format='PNG')
    actor_pic=client.post('/api/projects/'+first+'/references/import',headers=headers,files={'file':('Mara.png',portrait.getvalue(),'image/png')}).json()['asset_id']
    key_body={'revision':0,'kind':'prop','name':'Silver key','description':'Broken into two silver pieces','reference_ids':[pic]}
    key=post(mem+'/facts',key_body)
    mara=post(mem+'/facts',{'revision':0,'kind':'character','name':'Mara','description':'Red scarf','cast_id':actor['id'],'pronunciation':'MAH-rah','reference_ids':[actor_pic]})
    post(mem+'/handoff',{'revision':0,'planned':'Mara opens the door.','actual':'Mara broke the key.','line_ids':[line['id']],
                        'scene_ids':[old_scene['id']],'fact_ids':[key['id']],'last_frame_id':pic})
    binding=post(next_mem+'/shots/'+close['id'],{'revision':0,'fact_ids':[key['id'],mara['id']]})
    post(next_mem+'/shots/'+sky['id'],{'revision':0,'fact_ids':[]})
    refs_by_source={store.one("SELECT json_extract(metadata,'$.story_source') source FROM assets WHERE id=?",(i,))['source']:i for i in binding['reference_ids']}
    local=refs_by_source[pic]
    assert actor_pic in refs_by_source and refs_by_source[actor_pic]!=actor_pic
    assert local!=pic and store.one('SELECT project_id,sha256 FROM assets WHERE id=?',(local,))=={
        'project_id':next_project,'sha256':store.one('SELECT sha256 FROM assets WHERE id=?',(pic,))['sha256']}
    p=store.project(next_project)
    creative=director.context(p,close['id'])
    assert creative['story_memory']['previous']['lines'][0]['text']=='It snapped in two.'
    assert creative['shared_production']['summary']=='The missing heir returns.'
    prompt,workflow,refs=continuity.visual_inputs(store.scene(close['id']),p,'image')
    assert workflow=='qwen-image-21-reference' and set(refs)==set(refs_by_source.values())
    assert all(text in prompt for text in ['Broken into two','MAH-rah','Vivian','Mara broke the key','It snapped in two.'])
    with Store(store.path).connect() as con:
        assert story_memory.shot(con,close['id'])['signature']==binding['signature']
    fixture=tmp_path/'unrelated-approved.png';Image.new('RGB',(64,64),'blue').save(fixture)
    accepted=media.add_asset(next_project,sky['id'],None,'image',fixture)
    media.select_asset(accepted['id'],approve=True)
    snapshot={'context':creative,'scene_id':close['id']}
    post(next_mem+'/facts',{**key_body,'id':key['id'],'revision':1,'description':'Both pieces were melted.'})
    # Approval happened while the model was working. The late answer still carries its original signature.
    proposal=director.add_proposal(p,'late-model-answer','director',{'reply':'Show the broken pieces.',
      'actions':[{'action':'revise_scene','scene_id':close['id'],'summary':'Hold up the key.'}]},snapshot)
    history=client.get('/api/projects/'+next_project+'/director',headers=headers).json()
    assert next(x for x in history['proposals'] if x['id']==proposal)['story_stale']
    assert client.post('/api/proposals/'+proposal+'/apply',headers=headers).status_code==409
    state=client.get('/api/'+next_mem,headers=headers).json()
    assert [s['id'] for s in state['affected']]==[close['id']]
    assert [s['id'] for s in client.get('/api/'+mem,headers=headers).json()['affected']]==[close['id']]
    assert state['shot_facts'][close['id']]['signature']==binding['signature']
    with pytest.raises(Conflict,match='reattach'):
        production.snapshot_for(store.scene(close['id']),p,'image')
    assert store.scene(sky['id'])['revision']==1 and store.scene(close['id'])['revision']==1
    assert store.scene(sky['id'])['selected_image_id']==accepted['id'] and store.one('SELECT approved FROM assets WHERE id=?',(accepted['id'],))['approved']
    assert store.all('SELECT id FROM jobs')==[]
    reattached=post(next_mem+'/shots/'+close['id'],{'revision':1,'fact_ids':[key['id'],mara['id']]})
    assert 'Both pieces were melted.' in reattached['prompt']
    assert reattached['signature']!=binding['signature'] and set(reattached['reference_ids'])==set(refs_by_source.values())


def test_approved_plan_binds_only_declared_facts_and_freezes_render_sources(connected,monkeypatch):
    client,headers,store=connected
    p=store.create_project('A pocketful of keys',settings={'episode_timing':{'beat':'She empties her pockets.'}})
    path='/api/projects/'+p['id']+'/story-memory'
    fact=client.post(path+'/facts',headers=headers,json={'revision':0,'kind':'prop','name':'Coin','description':'Dented brass.'}).json()
    def scene(title,ids):
        return {'title':title,'summary':title,'image_prompt':'Still of '+title,'video_prompt':'Motion of '+title,'story_fact_ids':ids}
    body={'title':'Pockets','synopsis':'An empty pocket','style_guide':'Ink','scenes':[scene('The coin',[fact['id']]),scene('The empty sky',[])]}
    proposal=director.add_proposal(p,'plan-job','plan',body,{'context':director.context(p)})
    approved=client.post('/api/proposals/'+proposal+'/apply',headers=headers)
    assert approved.status_code==200,approved.text
    a,b=approved.json()['scenes']
    memory=client.get(path,headers=headers).json()
    assert memory['shot_facts'][a['id']]['fact_ids']==[fact['id']]
    assert not memory['shot_facts'][b['id']]['fact_ids']
    # The test verifies snapshot construction. Rendering requires a real qualified adapter and model.
    monkeypatch.setattr(production.registry,'get',lambda _: {'status':'ready','workflow_hash':'test','constraints':{},'capabilities':{}})
    monkeypatch.setattr(production.registry,'build',lambda *args:None)
    snap=production.snapshot_for(a,store.project(p['id']),'image')
    assert snap['story_inputs']['facts']==[{'id':fact['id'],'revision':1}]
    assert 'She empties her pockets' in snap['positive_prompt'] and 'Dented brass.' in snap['positive_prompt']
    assert production.snapshot_signature(snap,'image')==production.stage_signature(a,store.project(p['id']),'image')
    assert 'Dented brass.' not in continuity.visual_inputs(b,store.project(p['id']),'image')[0]


def test_fact_revision_and_evidence_cannot_cross_project_boundaries(connected):
    client,headers,store=connected
    a,b=[store.create_project(n)['id'] for n in ['First','Elsewhere']]
    prefix='/api/projects/'+a+'/story-memory'
    other=store.add_scene(b,'Foreign shot',{})
    data={'revision':0,'name':'Spare key','description':'In the drawer','kind':'prop'}
    fact=client.post(prefix+'/facts',headers=headers,json=data).json()
    assert client.post(prefix+'/facts',headers=headers,json={**data,'id':fact['id']}).status_code==409
    assert client.post(prefix+'/handoff',headers=headers,json={'revision':0,'actual':'Missing','scene_ids':[other['id']]}).status_code==422
    assert client.post('/api/projects/'+b+'/story-memory/shots/'+other['id'],headers=headers,json={'revision':0,'fact_ids':[fact['id']]}).status_code==422
    assert client.post(prefix+'/handoff',headers=headers,json={'revision':0,'actual':'Missing','take_id':'unapproved'}).status_code==422
    assert client.get(prefix,headers=headers).json()['handoff']['revision']==0


def test_pending_story_work_is_superseded_and_submission_rechecks_the_claim(connected,monkeypatch,tmp_path):
    client,headers,store=connected
    p=store.create_project('The magician',mode='automatic')
    scene=store.add_scene(p['id'],'Hands',{'image_prompt':'The magician holds a key.'})
    path='/api/projects/'+p['id']+'/story-memory'
    body={'revision':0,'kind':'prop','name':'Key','description':'Solid iron'}
    fact=client.post(path+'/facts',headers=headers,json=body).json()
    bind=path+'/shots/'+scene['id']
    client.post(bind,headers=headers,json={'revision':0,'fact_ids':[fact['id']] }).raise_for_status()
    monkeypatch.setattr(production.registry,'get',lambda _: {'status':'ready','workflow_hash':'test','constraints':{},'capabilities':{}})
    monkeypatch.setattr(production.registry,'build',lambda *args:({'graph':'test'},{}))
    monkeypatch.setattr(production.registry,'info',{'test':{}})
    snapshot=production.snapshot_for(scene,p,'image')
    queued=production.queue_snapshot('image',snapshot)
    submitted=production.queue_snapshot('image',snapshot,force=True)
    store.execute("UPDATE jobs SET status='submitted',comfy_prompt_id='already-submitted' WHERE id=?",(submitted['id'],))
    updated={**body,'id':fact['id'],'revision':1,'description':'Broken iron'}
    client.post(path+'/facts',headers=headers,json=updated).raise_for_status()
    production.update_job(queued['id'],'queued',error='Earlier asynchronous hardware status')
    assert store.one('SELECT status FROM jobs WHERE id=?',(queued['id'],))['status']=='superseded'
    assert store.one('SELECT status FROM jobs WHERE id=?',(submitted['id'],))['status']=='submitted'
    # A result already submitted can finish as a candidate, without auto-selecting obsolete inputs.
    picture=tmp_path/'returned.png';Image.new('RGB',(64,64),'silver').save(picture)
    candidate=media.add_asset(p['id'],scene['id'],None,'image',picture)
    dispatcher=production.Dispatcher()
    asyncio.run(dispatcher.finalize(submitted,candidate))
    assert not store.scene(scene['id'])['selected_image_id']
    assert store.one('SELECT id FROM assets WHERE id=?',(candidate['id'],))
    store.execute("UPDATE jobs SET status='completed' WHERE id=?",(submitted['id'],))
    client.post(bind,headers=headers,json={'revision':1,'fact_ids':[fact['id']]}).raise_for_status()
    renewed=production.queue_snapshot('image',production.snapshot_for(scene,p,'image'))
    requested=[]
    async def available(*_):return None
    monkeypatch.setattr(dispatcher,'available',available)
    # The episode timing can change outside the story editor. Make that edit after preflight,
    # immediately before the dispatcher transaction, and verify the external prompt is never sent.
    def endpoint(request):
        requested.append(request.url.path)
        assert request.url.path=='/system_stats'
        config={**p['settings'],'episode_timing':{'beat':'The magician drops the key.'}}
        store.execute('UPDATE projects SET settings=? WHERE id=?',(json.dumps(config),p['id']))
        return httpx.Response(200,json={'system':{}})
    fake=httpx.AsyncClient(transport=httpx.MockTransport(endpoint))
    monkeypatch.setattr(production.httpx,'AsyncClient',lambda **opts:fake)
    asyncio.run(dispatcher.execute(renewed))
    assert requested==['/system_stats']
    assert store.one('SELECT status FROM jobs WHERE id=?',(renewed['id'],))['status']=='superseded'

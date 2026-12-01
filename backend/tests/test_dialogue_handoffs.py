import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from .test_foundation import connected
from studio import director, exports, script_audio, script_planning
from studio.store import encode,now


def test_dialogue_follows_shots_in_storyboard_and_cut_and_placement_is_idempotent(connected):
    client,headers,store=connected
    p=store.create_project('Three shots')
    pid=p['id']
    scenes=[store.add_scene(pid,t,{'duration':5}) for t in ('First','Middle','Last')]
    base='/api/projects/'+pid
    def post(path,body):
        r=client.post(base+path,headers=headers,json=body);assert r.status_code==200,r.text
        return r.json()
    def asset(identifier,scene,kind,duration):
        store.execute('INSERT INTO assets(id,project_id,scene_id,kind,metadata,created) VALUES(?,?,?,?,?,?)',
                      (identifier,pid,scene,kind,encode({'duration':duration}),now()))
    def record(line,seconds):
        aid='speech-'+line['id']
        asset(aid,None,'audio',seconds)
        script_audio.apply_take({'id':'job-'+line['id'],'project_id':pid},
            {'inputs':{'line_id':line['id'],'line_revision':1}},{'id':aid})
        return aid
    a=post('/lines',{'text':'First line in the last shot','scene_id':scenes[2]['id']})
    assert a['start']==10
    aid=record(a,1.2)
    b=post('/lines',{'text':'Second line in this shot','scene_id':scenes[2]['id']})
    assert b['start']==pytest.approx(11.45)
    bid=record(b,1)
    fixed=post('/lines',{'text':'Manually timed','scene_id':scenes[0]['id'],'start':1.75})
    fid=record(fixed,.8)
    intro=post('/lines',{'text':'Added later, belongs at the opening','scene_id':scenes[1]['id']})
    iid=record(intro,1)
    assert intro['start']==5
    clips=[]
    for index in [1,2,0]:
        scene=scenes[index]['id'];image='image-'+scene;asset(image,scene,'image',8)
        clips.append({'id':scene,'scene_id':scene,'asset_id':image,'trim_out':6,'speed':2,'transition':'fade'})
    exports.save_timeline(pid,1,clips,[],{**p['timeline']['settings'],'fps':30,'transition_duration':.4})
    def place():return post('/lines/'+a['id']+'/place',{'revision':1,'asset_id':aid})
    one=place()
    # The last storyboard shot is now the second clip and its incoming transition begins at 2.60s.
    assert one['audio'][0]['start']==pytest.approx(2.6)
    assert one['audio'][0]['script_line_id']==a['id'] and place()['revision']==one['revision']
    bulk=post('/sound/place-script',{})
    starts={t['asset_id']:t['start'] for t in bulk['audio']}
    assert starts==pytest.approx({aid:2.6,bid:4.05,fid:1.75,iid:0})
    assert place()['revision']==bulk['revision'] and post('/sound/place-script',{})['revision']==bulk['revision']
    # Simulate the duplicate that older individual + bulk placement left behind.
    legacy={**bulk['audio'][0],'id':'old-individual'};legacy.pop('script_line_id')
    exports.save_timeline(pid,bulk['revision'],clips,[*bulk['audio'],legacy],bulk['settings'])
    assert len(place()['audio'])==4
    for _ in range(2):post('/sound/place',{'asset_id':aid,'start':2.6})
    kept=post('/sound/place-script',{})
    assert len(kept['audio'])==6 and sum(t.get('placement')=='sound' for t in kept['audio'])==2
    rearranged=exports.save_timeline(pid,kept['revision'],[clips[1],clips[2],clips[0]],kept['audio'],kept['settings'])
    placed={t['script_line_id']:t['start'] for t in rearranged['audio'] if t.get('script_line_id')}
    assert placed==pytest.approx({a['id']:0,b['id']:1.45,fixed['id']:1.75,intro['id']:5.2})
    # Moving or retiming an existing line keeps its recording.
    moved=client.patch(base+'/lines/'+a['id'],headers=headers,json={'revision':1,'text':a['text'],'scene_id':None,'start':.5}).json()
    assert moved['selected_asset_id']==aid and moved['start']==.5 and moved['scene_id'] is None
    assert client.post(base+'/lines/'+a['id']+'/place',headers=headers,json={'revision':1,'asset_id':aid}).status_code==409
    # A shot omitted from the cut calls for an editorial decision instead of using the beginning.
    current=store.project(pid)['timeline']
    with pytest.raises(ValueError,match='shot removed'):
        exports.save_timeline(pid,current['revision'],[clips[0]],current['audio'],current['settings'])
    exports.save_timeline(pid,current['revision'],[clips[0]],[],current['settings'])
    refused=client.post(base+'/sound/place-script',headers=headers,json={})
    assert refused.status_code==422 and 'missing from the saved edit' in refused.json()['detail']


def test_outdated_script_drafts_can_be_dismissed_or_regenerated_with_the_original_request(connected,monkeypatch):
    client,headers,store=connected
    p=store.create_project('Dialogue revisions');pid=p['id']
    base='/api/projects/'+pid+'/script-drafts'
    script_planning.migrate()
    original={'model':'local','count':1,'instruction':'Write Mara’s reveal.'}
    store.execute("INSERT INTO jobs(id,project_id,kind,status,snapshot,dependencies) VALUES(?,?,?,'completed',?,'[]')",
                  ('finished',pid,'script',encode(original)))
    script={'characters':[],'lines':[{'speaker':'','text':'It was me.'}]}
    for proposal in ('old','alternative'):
        store.execute('INSERT INTO script_proposals VALUES(?,?,?,?,?,?,?)',(proposal,pid,'finished',script_planning.signature(pid),encode(script),'pending',now()))
    script_audio.save_line(pid,{'text':'A different opening'})
    assert all(r['stale'] for r in client.get(base,headers=headers).json())
    assert client.post(base+'/old/apply',headers=headers,json={}).status_code==409
    assert client.post(base+'/alternative/dismiss',headers=headers,json={}).status_code==200
    monkeypatch.setattr(director,'model_details',AsyncMock())
    first=client.post(base+'/old/regenerate',headers=headers,json={});assert first.status_code==200,first.text
    job_id=first.json()['job_id']
    assert client.post(base+'/old/regenerate',headers=headers,json={}).json()['job_id']==job_id
    pending=client.get(base,headers=headers).json()
    assert len(pending)==1 and pending[0]['regenerating']
    job=store.one('SELECT * FROM jobs WHERE id=?',(job_id,));snapshot=json.loads(job['snapshot'])
    assert snapshot['instruction']==original['instruction'] and snapshot['count']==1
    monkeypatch.setattr(director,'prepare_gpu',AsyncMock(return_value=None))
    monkeypatch.setattr(director,'unload',AsyncMock())
    monkeypatch.setattr(director,'structured',AsyncMock(return_value=script_planning.Script.model_validate(script)))
    asyncio.run(script_planning.execute(job,snapshot))
    latest=client.get(base,headers=headers).json()
    assert len(latest)==1 and not latest[0]['stale'] and latest[0]['id']!='old'
    assert store.one('SELECT status FROM script_proposals WHERE id=?',('old',))['status']=='replaced'

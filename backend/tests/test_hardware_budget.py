import asyncio
import json
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from .test_foundation import connected
from .test_resource_broker import telemetry
from studio import hardware_budget as budget, resource_broker as rb
from studio.store import encode, now


def test_budget_reports_simultaneous_shortfalls_and_missing_commit():
    profile = rb.required({'kind':'video','snapshot':{'width':640,'height':352,'frames':49}})
    readings = {'gpu':{'free':11*rb.GIB}, 'ram_available':8*rb.GIB, 'commit_limit':20*rb.GIB, 'commit_total':12*rb.GIB}
    disks = [{'roles':['cache','videos'], 'volume':'F:/', 'available':0}]
    rows = budget.checks(profile,readings,disks)
    assert [r['required']/rb.GIB for r in rows[:3]] == [13,9,10]
    assert {r['key'] for r in rows if r['state']=='low'} == {'vram','ram','commit','disk'}
    assert '11.00 GiB free' in budget.wait_reason(rows)
    assert budget.checks(profile,{**readings,'commit_limit':None,'commit_required':True})[2]['state']=='unknown'


def test_nvml_memory_survives_missing_temperature_or_utilization(monkeypatch):
    from studio import resources
    nvml = SimpleNamespace(nvmlInit=lambda: None,nvmlDeviceGetHandleByIndex=lambda _: object(),
                           nvmlDeviceGetMemoryInfo=lambda _: SimpleNamespace(total=100, free=70, used=30))
    monkeypatch.setitem(sys.modules,'pynvml',nvml)
    monkeypatch.setattr(resources,'_nvml',None)
    assert resources.resources()['gpu']['free']==70


def test_registered_offline_scratch_volume_stops_admission(connected,monkeypatch):
    from studio import storage
    _, _, store = connected
    storage.migrate()
    store.execute("INSERT INTO storage_roots VALUES('offline','X:/missing','missing',0)")
    store.execute("INSERT INTO storage_routes VALUES('cache','offline')")
    def offline(_):
        raise ValueError('Offline')
    monkeypatch.setattr(storage,'checked_root',offline)
    disks = budget.disk_checks('video',store)
    assert any(d['roles']==['cache'] and d['available'] is None for d in disks)
    assert 'could not be measured' in budget.wait_reason(budget.checks({'gpu_free':0,'ram_free':0},telemetry(),disks))


def test_calibration_export_is_explicit_isolated_and_idempotent(connected,monkeypatch):
    client, headers, store = connected
    original = store.create_project('Original',brief='Private creative work')
    options = client.get('/api/hardware/calibration',headers=headers)
    assert options.status_code==200 and len(options.json()['samples'])==5
    assert client.get('/api/hardware/calibration').status_code==401
    body={'request_id':str(uuid4()), 'sample':'sequence-export', 'confirmed':False}
    assert client.post('/api/hardware/calibration',headers=headers,json=body).status_code==422
    assert len(store.projects())==1
    body['confirmed']=True
    result=client.post('/api/hardware/calibration',headers=headers,json=body)
    assert result.status_code==200, result.text
    assert client.post('/api/hardware/calibration',headers=headers,json=body).json()==result.json()
    assert store.project(original['id'])==original
    job_id=result.json()['job_id']
    snap=store.job_detail(job_id)['snapshot']
    assert snap['timeline']['clips'][0]['trim_out']==30 and len(store.projects())==2
    monkeypatch.setattr(rb,'resources',telemetry)
    report=client.get('/api/hardware/jobs/'+job_id,headers=headers)
    assert report.status_code==200 and {r['key'] for r in report.json()['checks']}=={'ram','commit','disk'}
    disk=next(r for r in report.json()['checks'] if r['key']=='disk')
    assert disk['working_bytes'] > 0 and disk['required'] == disk['reserve'] + disk['working_bytes']
    assert client.get('/api/hardware/calibration',headers=headers).json()['runs'][0]['job_id']==job_id


@pytest.mark.parametrize('sample,kind,frames',[('still','image',49),('short-motion','video',49),('long-motion','video',81)])
def test_calibration_queues_real_visual_workflow_with_bounded_inputs(connected,sample,kind,frames):
    from studio.adapters import BUILTINS,DUMMY,qwen_graph,wan_graph,graph_hash
    client, headers, store = connected
    workflow = 'qwen-image-21' if kind=='image' else 'wan22-i2v'
    graph = qwen_graph(DUMMY,'test') if kind=='image' else wan_graph(DUMMY,'test','source.png')
    entry={**next(w for w in BUILTINS if w['id']==workflow),'status':'ready','graph':graph,'workflow_hash':graph_hash(graph),'reasons':[]}
    store.execute('INSERT INTO workflow_registry VALUES(?,?,?)',(workflow,encode(entry),now()))
    response=client.post('/api/hardware/calibration',headers=headers,json={'request_id':str(uuid4()),'sample':sample,'confirmed':True})
    assert response.status_code==200,response.text
    job = store.job_detail(response.json()['job_id'])
    assert job['kind']==kind and job['status']=='queued'
    snap = job['snapshot']
    assert (snap['width'],snap['height'],snap['frames'],snap['workflow_hash'])==(640,352,frames,entry['workflow_hash'])
    if kind=='video':
        assert snap['source_asset_id'] and snap['source_sha256']


def test_observed_profiles_preserve_floor_and_scope_to_driver_and_graph(connected):
    _, _, store = connected
    rb.migrate()
    t=telemetry(); t['gpu'].update(uuid='device',driver='a')
    job={'id':'now','kind':'image','snapshot':{'workflow_hash':'frozen','width':640,'height':352}}
    _,_,key=budget.identity(job,t)
    record={'signature':key,'outcome':'completed','gpu_used_peak':13*rb.GIB,'gpu_used_start':rb.GIB,'ram_used_peak':0,'ram_used_start':0}
    for i in range(3):
        store.execute('INSERT INTO resource_measurements VALUES(?,?,?)',(str(i),encode(record),now()))
    assert rb.observed_profile(job,t)['gpu_free'] >= 13*rb.GIB
    assert rb.observed_profile(job,{**t,'gpu':{**t['gpu'],'driver':'b'}})['gpu_free']==10*rb.GIB


@pytest.mark.parametrize('owner,match,free,expect_unload',[
    ('our-last',True,15,False),('our-last',False,15,True),('our-last',True,6,True),('foreign',True,15,False),
])
def test_warm_request_requires_owned_matching_workflow_and_full_headroom(connected,monkeypatch,owner,match,free,expect_unload):
    import httpx
    _,_,store=connected
    rb.migrate()
    pid=store.create_project('Cache')['id']
    store.execute("INSERT INTO jobs(id,project_id,kind,status,snapshot,dependencies,created) VALUES('our-last',?,'image','completed','{}','[]',0)",(pid,))
    telemetry_now=telemetry();telemetry_now['gpu'].update(uuid='device',driver='a',free=free*rb.GIB)
    monkeypatch.setattr(rb,'resources',lambda:telemetry_now)
    job={'id':'next','kind':'image','snapshot':{'workflow_hash':'x'}}
    broker=rb.ResourceBroker()
    broker.last_visual=('our-last',budget.identity(job,telemetry_now)[2] if match else 'different')
    calls=[]
    def server(req):
        calls.append(req.url.path)
        data = {'/queue':{'queue_running':[],'queue_pending':[]},'/history':{'h':{'prompt':[1,'x',{}, {'sceneflow':{'job_id':owner}}]}},
                '/api/ps':{'models':[]},'/free':{}}
        return httpx.Response(200,json=data[req.url.path])
    original=httpx.AsyncClient
    monkeypatch.setattr(rb.httpx,'AsyncClient',lambda **kwargs:original(transport=httpx.MockTransport(server),**kwargs))
    assert asyncio.run(broker.prepare_backend(job)) is None
    assert ('/free' in calls) == expect_unload
    assert (broker.cache_state == 'warm_eligible') == (owner=='our-last' and match and free==15)

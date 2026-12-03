import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from .test_foundation import connected
from studio import comfy_downloads as weights, model_library as models, storage


@pytest.fixture
def transfers(connected, monkeypatch, tmp_path):
    client,headers,db=connected
    monkeypatch.setattr(weights,'db',db)
    root=tmp_path/'models'
    root.mkdir()
    group=root/'diffusion_models'
    group.mkdir()
    payload=b'a small offline ComfyUI weight fixture'
    name='sample.safetensors'
    item={'path':'diffusion_models/'+name,'bytes':len(payload),'sha256':hashlib.sha256(payload).hexdigest(),
          'url':'https://huggingface.co/test/fixture/resolve/'+'a'*40+'/'+name}
    value={'id':weights.PACK,'revision':'fixture-pins','files':[item]}
    monkeypatch.setattr(weights,'manifest',lambda:value)
    monkeypatch.setattr(weights,'pick_folder',lambda title:str(root))
    monkeypatch.setitem(storage.settings,'disk_reserve_gb',0)
    async def engine():
        return {'model_folder':str(root),'connected':True,'models':[{'name':name,'installed':False}]}
    monkeypatch.setattr(weights,'engine_status',engine)
    return client,headers,db,root,item,payload


def review(t):
    client,headers,*_=t
    r=client.post('/api/setup/comfy/models/review',json={},headers=headers)
    assert r.status_code==200,r.text
    return r.json()


def begin(t,r):
    client,headers,db,*_=t
    body={'quote_id':r['id'],'confirm':True}
    result=client.post('/api/setup/comfy/models/download',json=body,headers=headers)
    assert result.status_code==200,result.text
    return db.one('SELECT * FROM model_downloads WHERE id=?',(result.json()['id'],))


def stub_http(monkeypatch, handler):
    factory=httpx.AsyncClient
    monkeypatch.setattr(models.httpx,'AsyncClient',lambda **kw:factory(transport=httpx.MockTransport(handler)))


def test_confirmed_transfer_resumes_hashes_and_preserves_existing(transfers,monkeypatch):
    client,headers,db,root,item,payload=transfers
    target=root/item['path']
    part=weights.partial_path(target)
    part.write_bytes(payload[:6])
    part.with_name(part.name+'.json').write_text(json.dumps(models.partial_descriptor(weights.manifest(),item)))
    got=review(transfers)
    assert got['download_bytes']==len(payload)-6 and got['destination']==str(root) and got['sufficient_space']
    assert client.post('/api/setup/comfy/models/download',json={'quote_id':got['id']},headers=headers).status_code==422
    assert client.post('/api/setup/comfy/models/download',json={'quote_id':got['id'],'confirm':True}).status_code==401
    row=begin(transfers,got)
    def serve(req):
        assert req.headers['range']=='bytes=6-' and str(req.url)==item['url']
        return httpx.Response(206,content=payload[6:],headers={'Content-Range':f'bytes 6-{len(payload)-1}/{len(payload)}'})
    stub_http(monkeypatch,serve)
    asyncio.run(models.manager.execute(row))
    assert target.read_bytes()==payload
    assert weights.latest()['status']=='completed' and not part.exists()
    assert client.get('/api/setup/comfy/models/download',headers=headers).json()['job']['destination']==str(root)
    assert review(transfers)['download_bytes']==0


def test_keep_conflicting_file_and_space_and_picker(transfers,monkeypatch):
    client,headers,db,root,item,payload=transfers
    target=root/item['path']
    target.write_bytes(b'x'*len(payload))
    result=review(transfers)
    assert result['conflicts']==[str(target)] and not result['files']
    assert client.post('/api/setup/comfy/models/download',json={'quote_id':result['id'],'confirm':True},headers=headers).status_code==422
    assert target.read_bytes()==b'x'*len(payload)
    monkeypatch.setattr(weights,'pick_folder',lambda title:None)
    assert review(transfers)=={'cancelled':True}


def test_preserve_file_created_during_download(transfers,monkeypatch):
    _,_,_,root,item,payload=transfers
    row=begin(transfers,review(transfers))
    target=root/item['path']
    def answer(req):
        target.write_bytes(b'another tool created me')
        return httpx.Response(200,content=payload)
    stub_http(monkeypatch,answer)
    with pytest.raises(ValueError,match='Another file appeared'):
        asyncio.run(models.manager.execute(row))
    assert target.read_bytes()==b'another tool created me'
    assert weights.partial_path(target).read_bytes()==payload


def test_bad_hash_or_size_never_published(transfers,monkeypatch):
    _,_,_,root,item,payload=transfers
    row=begin(transfers,review(transfers))
    stub_http(monkeypatch,lambda req:httpx.Response(200,content=b'z'*len(payload)))
    with pytest.raises(ValueError,match='verification'):
        asyncio.run(models.manager.execute(row))
    assert not (root/item['path']).exists()


def test_registry_has_publisher_sha_and_commit_for_every_required_model():
    value=weights.manifest()
    assert len(value['files'])==9
    for f in value['files']:
        assert len(f['sha256'])==64 and len(f['url'].split('/resolve/')[1].split('/')[0])==40

from studio.store import encode, now, uid
from .test_foundation import connected


def test_replacing_a_take_resolves_its_own_audio(connected):
    client, headers, store = connected
    project = store.create_project("Take replacement")
    scene = store.add_scene(project["id"], "Opening")
    path = f"/api/projects/{project['id']}/timeline"
    for asset_id, kind, job_id, streams in [
        ("first", "video", "render-one", 0), ("first-audio", "audio", "render-one", 1),
        ("second", "video", "render-two", 0), ("second-audio", "audio", "render-two", 1),
        ("muxed", "video", "render-three", 1), ("extra", "audio", "render-three", 1),
        ("imported", "video", None, 0),
    ]:
        store.execute("INSERT INTO assets(id,project_id,scene_id,job_id,kind,metadata,created) VALUES(?,?,?,?,?,?,?)",
                      (asset_id,project["id"],scene["id"],job_id,kind,encode({"duration":4,"audio_streams":streams}),now()))
    store.execute("UPDATE scenes SET selected_video_id=? WHERE id=?",("first",scene["id"]))
    edit = client.post(path+"/rebuild",json={},headers=headers).json()
    assert edit["clips"][0]["audio_asset_id"]=="first-audio"
    for take, expected in [("second","second-audio"), ("muxed",None), ("imported",None), ("first","first-audio")]:
        clip = {**edit["clips"][0], "asset_id":take, "trim_in":0, "trim_out":4}
        clip.pop("audio_asset_id",None)
        response = client.patch(path,json={**edit,"clips":[clip]},headers=headers)
        assert response.status_code==200, response.text
        edit = response.json()
        assert edit["clips"][0].get("audio_asset_id")==expected


def test_export_history_matches_the_caption_revision_used_by_master_assembly(connected):
    from studio import master_export, music_planning
    client, headers, store = connected
    project = store.create_project("Captions")
    path = f"/api/projects/{project['id']}/exports"
    meta = {"timeline_revision":project["timeline"]["revision"]}
    identifier = uid()
    store.execute("INSERT INTO assets(id,project_id,kind,metadata,created) VALUES(?,?,?,?,?)",
                  (identifier,project["id"],"export",encode(meta),now()))
    assert client.get(path,headers=headers).json()["caption_revision"]==0
    assert master_export.current_export(project)["id"]==identifier
    items = [{"start":0,"end":1,"text":"Corrected line"}]
    music_planning.save_captions(project["id"],0,items,{"include_mp4":True})
    history = client.get(path,headers=headers).json()
    assert history["caption_revision"]==1
    assert history["items"][0]["metadata"].get("caption_revision",0)==0
    assert master_export.current_export(project) is None
    music_planning.save_captions(project["id"],1,items,{"include_mp4":False})
    assert client.get(path,headers=headers).json()["caption_revision"]==0
    assert master_export.current_export(project)["id"]==identifier


def test_export_from_outdated_review_does_not_queue_a_changed_cut(connected):
    client, headers, store = connected
    project = store.create_project("Reviewed revision")
    response = client.post(f"/api/projects/{project['id']}/export",headers=headers,
                           json={"revision":project["timeline"]["revision"]-1})
    assert response.status_code==409
    assert not store.jobs(project["id"])

import io
import json
import shutil
import subprocess
import wave

import pytest

from studio import exports, music_planning, script_audio, storage
from studio.store import encode, now, uid
from .test_foundation import connected
from .test_editing import editor, export, timeline


def test_overview_bootstrap_without_a_proxy_driver(connected,monkeypatch):
    from studio import resources
    client,headers,db=connected
    pid=db.create_project("Overview rehearsal")["id"]
    monkeypatch.setenv("ALL_PROXY","socks5://127.0.0.1:1")
    monkeypatch.setitem(resources.settings,"comfy_url","http://127.0.0.1:1")
    monkeypatch.setitem(resources.settings,"ollama_url","http://localhost:1")
    monkeypatch.setattr(resources,"_cache",(0,{}))
    status=client.get("/api/bootstrap",headers=headers)
    assert status.status_code==200
    payload=status.json()
    assert any(project["id"]==pid for project in payload["projects"])
    assert not payload["services"]["comfy"]["connected"] and not payload["services"]["ollama"]["connected"]


def asset(db, project_id, kind, **meta):
    key = uid()
    db.execute("INSERT INTO assets(id,project_id,kind,metadata,created) VALUES(?,?,?,?,?)",
               (key, project_id, kind, encode(meta), now()))
    return key


def line_edit(connected):
    _, _, db = connected
    pid = db.create_project("A late pickup")["id"]
    picture = asset(db, pid, "image", duration=12)
    tl = db.project(pid)["timeline"]
    exports.save_timeline(pid, tl["revision"], [dict(id=uid(), asset_id=picture, trim_out=12)], [], tl["settings"])
    first = script_audio.save_line(pid, dict(text="Bad news.", start=1))
    second = script_audio.save_line(pid, dict(text="Of course.", start=6))
    for line in [first, second]:
        audio = asset(db, pid, "audio", duration=2, script_line_id=line["id"], script_revision=1)
        script_audio.select_recording(pid, line["id"], 1, audio)
    return db, pid, first, second, script_audio.place_script(pid)


def test_pickup_replaces_one_waveform_and_linked_cues_through_the_api(connected, tmp_path, monkeypatch):
    client, headers, _ = connected
    from studio import media
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            pytest.skip("Local FFmpeg tools required")
        monkeypatch.setitem(media.settings, tool, shutil.which(tool))
    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(media, "ROOT", tmp_path)
    db, pid, first, second, tl = line_edit(connected)
    old, other = tl["audio"]
    old.update(start=1.3, trim_in=.1, trim_out=1.8, volume=.65)
    beds = [dict(id=uid(),asset_id=asset(db,pid,"audio",duration=12),role=role,trim_out=12) for role in ("music","effects")]
    exports.save_timeline(pid,tl["revision"],tl["clips"],[old,other,*beds],tl["settings"])
    unrelated = dict(start=6,end=8,text=second["text"],script_line_id=second["id"])
    sfx = dict(start=10,end=11,text="[bell rings]")
    music_planning.save_captions(pid,0,[dict(start=1,end=1.5,text="Bad",script_line_id=first["id"]),
        dict(start=1.5,end=2,text="news.",script_line_id=first["id"]),unrelated,sfx],
        dict(kind="authored",sync_line_updates=True,include_mp4=True))
    base = f"/api/projects/{pid}/lines/{first['id']}"
    revised = client.patch(base,json=dict(text="Worse news.",start=1,revision=1),headers=headers)
    assert revised.status_code==200, revised.text
    with pytest.raises(ValueError,match="placed script line"):
        exports.queue_export(pid)
    wav = io.BytesIO()
    with wave.open(wav,"wb") as out:
        out.setparams((1,2,16000,0,"NONE",""))
        out.writeframes(bytes(3*16000*2))
    response = client.post(base+"/import-recording?revision=2",files={"file":("pickup.wav",wav.getvalue(),"audio/wav")},headers=headers)
    assert response.status_code==200, response.text
    new = response.json()["selected_asset_id"]
    assert response.json()["placement"]=="updated"
    current = db.project(pid)["timeline"]
    edited, sibling, music, effect = current["audio"]
    assert [sibling,music,effect]==[other,*beds]
    assert edited["asset_id"]==new and all(t["asset_id"]!=old["asset_id"] for t in current["audio"])
    assert edited["id"]==old["id"] and edited["script_line_id"]==first["id"]
    assert edited["start"]==pytest.approx(1.3) and edited["trim_out"]==pytest.approx(2.8)
    assert edited["trim_in"]==.1 and edited["volume"]==.65 and edited["picture_review_required"]
    caption = music_planning.captions(pid)
    assert caption["revision"]==2 and caption["items"][1:]==[unrelated,sfx]
    assert caption["items"][0]==dict(script_line_id=first["id"],text="Worse news.",start=pytest.approx(1.3),end=pytest.approx(4.0))
    assert client.post(base+"/place",json={},headers=headers).json()["revision"]==current["revision"]
    assert client.post(base+"/select-recording",json=dict(asset_id=old["asset_id"],revision=2),headers=headers).status_code==422
    assert client.post(base+"/review-picture",json=dict(asset_id=new,revision=2),headers=headers).status_code==200
    assert not script_audio.view(pid)["lines"][0]["picture_review_required"]
    captions_url=f"/api/projects/{pid}/captions"
    saved=client.post(captions_url,json=dict(revision=caption["revision"],items=caption["items"],include_mp4=True),headers=headers)
    assert saved.status_code==200 and saved.json()["items"]==caption["items"]
    invalid=[{**unrelated,"script_line_id":uid()}]
    assert client.post(captions_url,json=dict(revision=saved.json()["revision"],items=invalid),headers=headers).status_code==422
    # A timing-only revision can keep the same recording, move its linked cues and preserve the hand offset.
    timing=client.patch(base,json=dict(text="Worse news.",start=2,revision=2),headers=headers)
    assert timing.status_code==200 and timing.json()["selected_asset_id"]==new
    moved=db.project(pid)["timeline"]["audio"][0]
    assert moved["start"]==pytest.approx(2.3) and moved["script_revision"]==3
    assert music_planning.captions(pid)["items"][0]["start"]==pytest.approx(2.3)


def test_baked_mix_refuses_duplicate_speech_including_after_unmute(connected):
    db,pid,first,_,tl = line_edit(connected)
    mixed = asset(db,pid,"audio",duration=12,provenance="Original produced episode dialogue, music and effects.")
    oldmix = dict(id=uid(),asset_id=mixed,role="music",trim_out=12)
    current = exports.save_timeline(pid,tl["revision"],tl["clips"],[oldmix,*tl["audio"]],tl["settings"])
    with pytest.raises(ValueError,match="full dialogue mix"):
        script_audio.place_line(pid,first["id"])
    with pytest.raises(ValueError,match="full dialogue mix"):
        exports.queue_export(pid)
    current["audio"][0]["mute"] = True
    current = exports.save_timeline(pid,current["revision"],current["clips"],current["audio"],current["settings"])
    assert script_audio.place_line(pid,first["id"])["revision"]==current["revision"]
    script_audio.verify_placed_dialogue(pid,current)


def test_legacy_duplicates_are_scoped_and_other_projects_cannot_take_a_line(connected):
    _,_,db = connected
    db,pid,first,second,tl = line_edit(connected)
    old,other=tl["audio"]
    old_asset = old["asset_id"]
    old.pop("script_line_id")
    db.execute("UPDATE assets SET metadata=? WHERE id=?",(encode(dict(duration=2)),old_asset))
    legacy = [old,{**old,"id":uid()},other]
    tl=exports.save_timeline(pid,tl["revision"],tl["clips"],legacy,tl["settings"])
    with pytest.raises(ValueError,match="appears twice"):
        exports.queue_export(pid)
    changed=script_audio.place(pid,old_asset)
    assert [t["script_line_id"] for t in changed["audio"]]==[first["id"],second["id"]]
    assert changed["audio"][1]==other
    assert changed["audio"][0]["id"]==old["id"]
    foreign=db.create_project("Another cut")["id"]
    with pytest.raises(KeyError):
        script_audio.save_line(foreign,dict(text="Wrong"),first["id"],1)
    with pytest.raises(ValueError):
        script_audio.select_recording(pid,second["id"],1,old_asset)
    latest=asset(db,pid,"audio",duration=2,script_line_id=first["id"],script_revision=1)
    job={"id":uid(),"project_id":pid}
    snapshot={"inputs":{"line_id":first["id"],"line_revision":1}}
    script_audio.apply_take(job,snapshot,{"id":latest})
    script_audio.select_recording(pid,first["id"],1,old_asset)
    script_audio.apply_take(job,snapshot,{"id":latest})
    assert script_audio.view(pid)["lines"][0]["selected_asset_id"]==old_asset


@pytest.mark.parametrize("enabled",[True,False])
def test_native_mp4_language_title_and_user_subtitle_default(editor,monkeypatch,enabled):
    db,m,p,*_ = editor
    monkeypatch.setattr(music_planning,"db",db)
    tl=timeline(editor)
    music_planning.save_captions(p["id"],0,[dict(start=.2,end=1.2,text="Take seven.")],dict(include_mp4=True))
    exports.save_timeline(p["id"],tl["revision"],tl["clips"],tl["audio"],
                          {**tl["settings"],"audio_language":"eng","subtitle_language":"eng","export_title":"Episode Seven","subtitle_default":enabled})
    _,path,_=export(editor)
    result=json.loads(subprocess.check_output([shutil.which("ffprobe"),"-v","error","-show_format","-show_streams","-of","json",str(path)]))
    video,audio,caption=result["streams"]
    assert (video["codec_name"],audio["codec_name"],caption["codec_name"])==("h264","aac","mov_text")
    assert audio["tags"]["language"]==caption["tags"]["language"]=="eng"
    assert caption["disposition"]["default"]==int(enabled)
    assert audio["disposition"]["default"]==video["disposition"]["default"]==1
    assert result["format"]["tags"]["title"]=="Episode Seven"


def test_native_stem_placement_hits_the_frame_sample_without_master_gain(editor):
    import math
    import struct
    db,modules,project,_,_,root=editor
    saved=timeline(editor,audio_mode="mixed")
    rate=48000
    count=12000
    # A swept tone distinguishes a 16-sample timing error from an AAC encoding difference.
    tone=[.25*math.sin(2*math.pi*(390*i/rate+5700*(i/rate)**2))*math.sin(math.pi*i/count)**2 for i in range(count)]
    recording=root/"temp"/"frame-aligned.wav"
    with wave.open(str(recording),"wb") as wav:
        wav.setparams((2,2,rate,0,"NONE","not compressed"))
        wav.writeframes(b"".join(struct.pack("<hh",round(s*32767),round(s*32767)) for s in tone))
    source=modules["media"].add_asset(project["id"],None,None,"audio",recording)
    at=1/24
    track=dict(id=uid(),asset_id=source["id"],role="voiceover",start=at,trim_out=count/rate)
    exports.save_timeline(project["id"],saved["revision"],[{**c,"mute":True} for c in saved["clips"]],
                          [track],{**saved["settings"],"preserve_mix_timing":True})
    _,path,_=export(editor)
    raw=subprocess.check_output([shutil.which("ffmpeg"),"-v","error","-i",str(path),"-map","0:a",
                                 "-af","pan=mono|c0=c0","-ar",str(rate),"-f","f32le","-"])
    samples=[value for (value,) in struct.iter_unpack("<f",raw)]
    target=round(at*rate)
    powers=sum(s*s for s in tone)
    def correlation(lag):
        return sum(s*samples[target+i+lag] for i,s in enumerate(tone)) / powers
    best=max(range(-25,26),key=correlation)
    assert abs(best)<=1
    assert correlation(best)==pytest.approx(1,abs=.025)

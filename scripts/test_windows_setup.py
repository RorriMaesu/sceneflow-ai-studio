"""Exercise the Windows installer, its real first launch, and a saved project in an isolated folder."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import time
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--existing", action="store_true", help="Reuse this test's exact release and prior installation.")
    args = parser.parse_args()
    work, installer = args.work_dir.resolve(), args.installer.resolve()
    work.mkdir(parents=True, exist_ok=True)
    studio = work / "First setup & edit"
    if studio.exists() and not args.existing:
        parser.error("Use a new work directory or explicitly pass --existing.")
    environment = dict(os.environ, TEMP=str(work), TMP=str(work), TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1",
                       HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9",
                       ALL_PROXY="http://127.0.0.1:9", NO_PROXY="127.0.0.1,localhost")
    environment.pop("STUDIO_PORT", None)
    out = {}

    def run(arguments, expect=0, cwd=None):
        result = subprocess.run([str(v) for v in arguments], capture_output=True, text=True,
                                errors="replace", timeout=180, env=environment, cwd=cwd)
        if result.returncode != expect:
            raise RuntimeError(f"{arguments[0]} returned {result.returncode}: {result.stderr[-500:]} {result.stdout[-500:]}")
        return result.stdout + result.stderr

    flags = ["--headless","--approved","--no-shortcut","--no-launch","--offline"]
    t0 = time.monotonic()
    with socket.socket() as occupied_port:
        try:
            occupied_port.bind(("127.0.0.1",8770))
            occupied_port.listen()
        except OSError:
            pass  # Another service on this PC already owns the normal Studio port.
        run([installer,"--install-dir",studio,*flags])
    out["setup_elapsed_seconds"] = round(time.monotonic() - t0, 2)
    state = json.loads((studio/"local/windows-setup.json").read_text("utf-8"))
    assert (studio/"Open SceneFlow.cmd").is_file()
    assert all(Path(state[k]).is_relative_to(studio) for k in ("python","ffmpeg","ffprobe"))
    port = int(state["port"])
    assert port != 8770
    out["automatic_available_loopback_port"] = port
    tools = json.loads((studio/"config/settings.json").read_text("utf-8"))
    assert not tools["auto_start_comfy"] and not tools["auto_start_ollama"]
    assert tools["setup_complete"]
    with sqlite3.connect(studio/"database/studio.sqlite3") as db:
        roles = dict(db.execute("SELECT role,path FROM storage_routes JOIN storage_roots ON root_id=id"))
        assert set(roles) == {"models","cache","images","videos","music","speech","effects","exports","backups"}
        assert all(Path(path) == studio/"library" for path in roles.values())
        if not args.existing:
            assert db.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    out["offline_workspace_ready_before_first_launch"] = True
    test_clip = work / "verify export.mp4"
    run([state["ffmpeg"],"-v","error","-f","lavfi","-i","color=c=blue:s=160x90:r=24","-f","lavfi",
         "-i","sine=frequency=440:sample_rate=48000","-t","1","-c:v","libx264","-pix_fmt","yuv420p",
         "-c:a","aac","-y",test_clip])
    streams=json.loads(run([state["ffprobe"],"-v","error","-show_streams","-of","json",test_clip]))["streams"]
    assert [s["codec_name"] for s in streams] == ["h264","aac"]
    run([state["ffmpeg"],"-v","error","-xerror","-i",test_clip,"-f","null","-"])
    out.update(private_tools_checked=True,video_codecs=["h264","aac"],optional_services_started=False)
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def get(route, data=None, session=None):
        port=int(json.loads((studio/"local/windows-setup.json").read_text("utf-8"))["port"])
        base=f"http://127.0.0.1:{port}"
        headers={"Origin":base,"Content-Type":"application/json"}
        if session:headers["Authorization"]="Bearer "+session
        req=urllib.request.Request(base+route, data=json.dumps(data).encode() if data is not None else None,headers=headers)
        with http.open(req,timeout=20) as res:return res.read()
    helper = studio / "SceneFlowSetup.exe"
    running=False
    try:
        with socket.socket() as conflict:
            try:
                conflict.bind(("127.0.0.1", port))
                conflict.listen()
            except OSError:
                pass  # Another process already occupies the saved port.
            run([helper,"--open","--headless","--no-browser"])
            running=True
            changed = json.loads((studio/"local/windows-setup.json").read_text("utf-8"))
            assert int(changed["port"]) != port
            port = int(changed["port"])
        out["recovered_from_occupied_saved_port"] = True
        current=json.loads(get("/api/health"))
        assert current["workspace_key"] == hashlib.sha256(os.path.normcase(str(studio)).encode()).hexdigest()[:24]
        endpoint=json.loads((studio/"config/agent-endpoint.json").read_text("utf-8"))
        assert endpoint["port"]==port
        with socket.socket() as contender:
            contender.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:
                contender.bind(("127.0.0.1",port))
            except OSError:
                pass
            else:
                raise AssertionError("Windows allowed another socket to bind this Studio's live port")
        out["agent_exclusively_owns_its_live_port"] = True
        assert "Pairing code:" not in (studio/"logs/agent_launcher_stdout.log").read_text("utf-8")
        assert b'<script type="module"' in get("/")
        code=json.loads((studio/"config/agent.json").read_text("utf-8"))["pair_code"]
        token=json.loads(get("/api/pair",{"code":code}))["token"]
        item=json.loads(get("/api/projects",{"title":"First launch proof"},token))
        assert any(p["id"]==item["id"] for p in json.loads(get("/api/bootstrap",session=token))["projects"])
        out["paired_real_project_created"]=True
        agent=(studio/"config/agent.pid").read_text()
        run([helper,"--headless","--open","--no-browser"])
        assert (studio/"config/agent.pid").read_text()==agent
        out["repeat_open_reused_service"]=True
        run([helper,"--stop","--headless"])
        running=False
        run([os.environ["COMSPEC"],"/d","/c","call","Open SceneFlow.cmd","--headless","--no-browser"],cwd=studio)
        for _ in range(40):
            try:
                if json.loads(get("/api/health")).get("workspace_key")==current["workspace_key"]:
                    running=True
                    break
            except OSError:
                time.sleep(.5)
        assert running, "The installed Open SceneFlow command did not reopen this workspace."
        out["installed_shortcut_reopened_workspace"]=True
        run([helper,"--stop","--headless"]);running=False
        # A repeat installer launch may be idempotent; saved projects must survive it.
        run([installer,"--install-dir",studio,*flags])
        run([helper,"--headless","--open","--no-browser"])
        running=True
        assert any(p["id"]==item["id"] for p in json.loads(get("/api/bootstrap",session=token))["projects"])
        out["repeat_install_preserved_project"]=True
    finally:
        if running:run([helper,"--stop","--headless"])
    unrelated = work / "Occupied directory"
    unrelated.mkdir(exist_ok=True)
    marker=unrelated/"keep.txt"
    marker.write_text("Existing work")
    run([installer,"--install-dir",unrelated,*flags],expect=1)
    assert list(unrelated.iterdir())==[marker] and marker.read_text()=="Existing work"
    out["unrelated_folder_preserved"]=True
    second = work / "Second Studio"
    run([installer,"--install-dir",second,*flags])
    studios = [studio, second]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        shared_port = probe.getsockname()[1]
    for folder in studios:
        receipt = folder/"local/windows-setup.json"
        saved = json.loads(receipt.read_text("utf-8"))
        saved["port"] = str(shared_port)
        receipt.write_text(json.dumps(saved), encoding="utf-8")
    def open_studio(folder):
        run([folder/"SceneFlowSetup.exe","--headless","--open","--no-browser"])
    def verify_owner(folder):
        saved_port = int(json.loads((folder/"local/windows-setup.json").read_text("utf-8"))["port"])
        with http.open(f"http://127.0.0.1:{saved_port}/api/health",timeout=8) as response:
            key = json.load(response)["workspace_key"]
        assert key == hashlib.sha256(os.path.normcase(str(folder)).encode()).hexdigest()[:24]
        return saved_port
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(open_studio, studios))
        first_port, second_port = map(verify_owner, studios)
        assert first_port != second_port and shared_port in (first_port, second_port)
        receipt=studio/"local/windows-setup.json"
        stale=json.loads(receipt.read_text("utf-8"))
        stale["port"]=str(second_port)
        receipt.write_text(json.dumps(stale),encoding="utf-8")
        open_studio(studio)
        assert verify_owner(studio)==first_port
        out["recovered_running_workspace_from_stale_receipt"] = True
        # An explicit port keeps its meaning. A failed override must not change the receipt.
        run([helper,"--open","--headless","--no-browser","--port",second_port],expect=1)
        assert verify_owner(studio)==first_port and verify_owner(second)==second_port
        out["parallel_workspaces_opened_at_distinct_verified_addresses"] = True
        out["explicit_foreign_port_preserved_both_workspaces"] = True
    finally:
        for folder in studios:
            run([folder/"SceneFlowSetup.exe","--headless","--stop"])
    (work/"installer-verification.json").write_text(json.dumps(out,indent=2),encoding="utf-8")
    print(json.dumps(out,indent=2))


if __name__=="__main__":
    main()


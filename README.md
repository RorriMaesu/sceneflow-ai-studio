# SceneFlow AI Studio

A local filmmaking studio for planning scenes, generating starting stills, animating their exact images, reviewing takes and assembling a movie. The public React interface connects to an authenticated Windows agent on your computer.

**Release 0.20 — easier Windows setup and reviewed updates.** Download the Windows app ZIP, unpack it on a drive with space, then open START_STUDIO. The private setup adds the Studio program and media tools without requiring a separate Python or Node installation. Inside Studio, one reviewed setup downloads a chosen tool, installs its private program and runs a sample. Application updates stage verified files and retain a rollback; model updates remain separate. [Full studio release ledger](docs/FULL_SUITE_RELEASES.md). LTX, face lip-sync, singing mouth animation and voice cloning remain unavailable.

- [Published interface](https://rorrimaesu.github.io/sceneflow-ai-studio/)
- [Verification ledger](docs/EVIDENCE.md)
- [Optimized build plan](docs/BUILD_PLAN.md)
- [Requirements coverage](docs/REQUIREMENTS.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)

The completed local proof includes an eight-scene, 26.533333-second H.264 movie: 1920×1080, 30 fps, 796 decoded frames, silent, with a fade-through-black loop boundary. Source animation was generated at 640×352 and scaled during assembly. Private movies and production data are excluded from Git.

## Open this installation

Choose **Create a video**, describe your idea and select an approximate length and shape. Assisted is recommended. The local Director can propose scenes for your review; creating a project does not start photo/video generation. Follow the five project steps and use **Save video → Create finished video → Download MP4** when your edit is ready. Advanced tools remain available under Settings and each video's advanced controls.

Scene, story, look, project-setting and timeline drafts remain in the browser where you edited them until saved or discarded. Finishing blocks an unapplied timeline draft. Saving applies a new revision to the local studio; active renders keep their original inputs and earlier media remains available. A full novice-user study has not yet been conducted.

Open `M:\AI-Video-Studio\START_STUDIO.bat`. It starts available local services, starts or reconnects the owned agent, creates a one-use pairing code and opens the private interface. Production continues after the browser closes. `STOP_STUDIO.bat` stops this agent; saved generation jobs can reconnect on the next launch.

The Pages interface uses the same local data. Enter the launcher's code, or create one under **Settings → Create code for another browser**. Codes expire after ten minutes and are consumed once. Paired sessions last seven days and can be revoked in Settings.

## Install on another Windows PC

1. Download **SceneFlow Windows app** from [Releases](https://github.com/RorriMaesu/sceneflow-ai-studio/releases/latest).
2. Unpack it into a dedicated folder on a drive with room. Avoid unpacking it inside another ComfyUI installation.
3. Open **START_STUDIO.bat** and review the private program setup. Initial setup allows up to 400 MB of downloads and needs 3 GB free. Models are optional and reviewed separately inside the app.
4. In **Setup & downloads**, choose recommended folders or your own folders, then install only the voices, music, effects or caption tools you want. Studio downloads, verifies, installs private program files and queues a sample in order. Large model setups show their own total and working-space review.
5. Keep your existing ComfyUI and local Ollama installations for visuals and story assistance. Connect them in Settings. SceneFlow does not install or alter GPU drivers or ComfyUI's Python.

A developer source checkout still requires building `frontend` with Node before packaging. The Windows app ZIP includes the built interface, Windows setup source/helper and hash-verified backend package list. Studio's private Python and packages live in its own folder; no global Python or Node installation is required for that ZIP. Startup logs are local under `logs/`.

**Updates:** Setup separates application updates from creation-model metadata. Check → prepare verified package → update and reopen while idle. Program dependency changes require a separately reviewed setup. An interrupted or failed application update restores application files before opening. Current projects, models, recordings and pairing remain local; the update backup also retains a database snapshot for advanced recovery.

The launcher reuses running services. If it starts Ollama, it honors your existing `OLLAMA_MODELS` setting or Ollama's default model folder. Set `ollama_models` in private `config/settings.json` to choose another folder explicitly. Studio starts a configured ComfyUI launcher from its own directory. The default launcher path is `M:\ComfyUI\run_nvidia_gpu.bat`. Other installations can set `comfy_launcher`, `auto_start_comfy` and `auto_start_ollama` in the same settings file.

A browser may ask for local-network permission. The agent-served interface at `http://127.0.0.1:8770` provides a same-origin fallback. Independent Edge/Chrome permission grant, deny and revoke cases remain unverified in this session because those browsers were unavailable to the test tools.

## Create a timed episode

Choose **Create a production** (or **Generate from an idea** on first launch), then select **Episode with a target runtime**. Enter a premise, style and runtime. A 20-minute target starts with ten two-minute sequences. Edit the story beats yourself or request a draft from your connected local planning model. **Create episode plan** saves the plan. Approving it creates the sequence workspaces.

Open a sequence to review its shots, listen to scratch narration and choose the takes. In **Story**, save recurring cast, props and locations, then approve what actually happened at the end of the sequence. The next sequence can use that handoff. The episode workspace shows the target alongside the running time of finished sequence files. After exporting the sequences, open assembly to save the episode MP4.

Use **Activity → Calibrate this computer** to measure a sample before committing to a long render. A queued task can show how much graphics memory, computer memory, Windows commit headroom and drive space are available. You can pause an episode and reopen it while keeping the reviewed work.

## Production modes

**Assisted / Hybrid** is the default. Review stills, video takes and the timeline at independent checkpoints. Other scenes can continue while a review waits. Storyboard and prompt reviews can also be enabled.

**Autopilot / Automatic** plans empty projects when a planning model is selected, reuses compatible work, chooses technically valid takes according to its settings and assembles the movie after reviews are clear. Without visual QA, selection uses technical acceptance.

**Manual** provides explicit planning, generation, selection and export commands. Mode changes retain revisions, attempts and assets. Active renders keep frozen inputs. Pending work is updated only for affected scenes and stages.

Scene drafts stay in the browser until saved or discarded. Revision conflicts require a refresh. The Director presents typed proposals that apply atomically after review: scene creation, targeted prompt changes and style-guide edits. Operational controls remain explicit.

The Director can also propose duration, seed and installed-workflow changes. Generation, visual-review and queue proposals require the explicit **Include generation and queue command proposals** opt-in, followed by proposal approval. Creative-only requests use a narrower schema. Setting fields cannot be disguised as generation operations. Reviewed operations persist until a dispatcher boundary, retain exact target revisions and fail safely if the target or project settings changed.

Production settings expose attempts per new video stage, zero-to-two quality retries, an elapsed run budget and failure policies. Budgets include waiting and stop before a new automatic job; active jobs finish. Resume starts a new budget window. Explicit scene work, review and exports preserve the paused state of other production. Partial exports respect review gates and preserve manually edited cuts.

## Editing and sound

The timeline supports drag/button reordering, trims, speed, duplicate/split/remove, replacement takes, local undo/redo and saved-revision restoration. Playback order is independent of generation order. Exports freeze the timeline and verify source hashes.

The shared playhead previews the current draft continuously with cuts and approximate browser audio levels. It supports seeking, snapping to clip boundaries, direct trim sliders and imported-audio waveforms. **Render saved preview** makes a smaller H.264 movie with the exact saved transitions, loops and sound mix, without changing final export settings or resuming paused generation.

Sound can be discarded, preserved or mixed with imported music, voiceover and effects. Controls include placement, trims, volume, mute, fades and music ducking. Generated audio sidecars share the exact scene and job and are included once.

Exports include H.264/H.265, pad/crop fitting, configurable size/frame rate, cuts/fades/dissolves, repeated loops and boundary blending. FFprobe and full decoding verify output. Loop blending cannot establish seamless scene continuity.

## Optional visual QA

**AI Quality Control starts off.** Its model is independent and must advertise local vision capability. Reviews can run automatically, manually, on selected candidates or on suspicious outputs.

New video reviews inspect seven evenly spaced samples and the saved visual references. Actual sampled frames can be opened without AI inference. Technical measurements are separate from advisory visual scores; samples cannot establish complete motion adherence or sound quality. The tested model returned conflicting high scores and regeneration advice; the interface flags contradictions for human review and prevents them from triggering regeneration.

Quality retries require an actionable low-scoring failure, preserve earlier attempts, stop without improvement and are limited to two per stage. Manual approval takes precedence.

Acceptance advice with low confidence, low component scores or a high-severity issue also requires human review. A review can request a creative-only Director correction proposal; it does not directly change prompts or start generation.

Observed timing ranges use matching completed presets and explicitly exclude unmeasured work, active jobs, reviews and waits. Draft/20-step/25-step presets and experimental higher resolution remain distinct from measured quality guarantees. Browser completion notifications are optional and require permission; they work while the browser remains open. An interface recovery screen reconnects to saved local work after a rendering error.

## Workflow limits

Verified native adapters: Qwen Image 2.1 INT8 and Wan 2.2 I2V A14B FP8 with the existing four-step Lightx2v LoRAs. The measured Studio baseline is 640×352 at 16 fps, up to 81 Wan frames. Registry limits do not guarantee that every larger preset fits memory.

The advanced editor imports API-format workflows with validated mappings, installed nodes/model choices, output nodes and conservative limits. Every image loader must map to the registered source still. Static reference media, audio conditioning and unapproved node classes require a separately verified adapter.

The visual bible selects up to three project-owned reference images and locked appearance rules. Qwen reference generation uses those exact files and verifies their hashes before submission. A scene can override references through its saved settings. Changing references or rules invalidates affected pending inputs while active jobs and old takes remain intact.

The correction canvas supports zoom, brush masks, erasing, brush undo, strength and step controls, and before/after comparison. Masked correction uses source-encoded Qwen latents with a noise mask, then composites against the original and rejects any change outside zero-mask pixels. Corrections remain unselected takes until approved. Supported target dimensions are multiples of 32 up to 2048 pixels; hardware capacity remains preset dependent.

Scene **Settings → Starting & ending frames** accepts an optional owned project image. The native Wan first/last adapter reuses the installed weights, freezes both image IDs/hashes, and invalidates only animation inputs when the ending changes. The starting still can also be the ending target for loop guidance. Conditioning cannot guarantee exact ending pixels or a seamless loop.

LTX synchronized generation was deferred at the user's request. Outpainting, neural upscaling and specialized video-editing models remain unconfigured. Large models and custom nodes are never downloaded automatically. Masked correction currently requires an opaque still so preservation includes the full visible source.

## Optional tray and studio care

Run `START_TRAY.bat` for a Windows notification-area menu. It opens the studio, stops only the owned agent, or exits the tray. It adds no automatic startup entry and changes no execution policy. Enable tray completion alerts in **Settings → Studio care**; browser notifications are separate. Windows settings can suppress alerts. The controller's assemblies and paths were checked; visual tray and operating-system alert delivery remain unverified.

Storage review considers only export scratch folders from terminal export jobs older than 24 hours. A session-bound 15-minute review freezes the file listing; changed files, active jobs, links and escaping paths are rejected. Quarantine moves the reviewed folders into `backups/cleanup/` with a recoverable journal. Restore refuses to overwrite new files. Quarantine does **not** release physical drive space; no purge or automatic deletion is provided. Project media, model files, installed tools and arbitrary temporary folders are excluded.

## Backup and restore

Open a project, then **Settings → Back up selected project**. Bundles are saved under `backups/` and can be downloaded through authenticated, expiring links. They include metadata, revisions, job provenance and original media with hashes.

Restore creates a separate paused project with fresh project/scene/job/asset IDs. It verifies media and rejects unsafe paths or cross-project references. Credentials, executables and global workflow registrations are not imported. Failed restores are quarantined under `backups/failed-restore-*`.

Episode timing, approvals and shared story memory live in the Studio database. For a complete installation backup, stop Studio and back up its database and project media together, including the media folders you configured on other drives. A single project bundle restores one sequence's media and editing history.

Private directories include `projects/`, `database/`, `config/`, `models/`, `tools/`, `logs/`, `cache/`, `temp/`, `local/` and `backups/`. The agent binds only to loopback and uses exact origin/host checks, revocable sessions, one-use WebSocket tickets and asset-scoped expiring media links with Range support.

## Development

Use the isolated Python environment, `PYTHONPATH=backend` and a separate `STUDIO_ROOT`. Run `python -m pytest --rootdir=. --confcutdir=backend/tests -q`. FFmpeg/FFprobe are needed for media integration tests. Keep `TEMP` and `TMP` on the project drive.

Frontend: `npm ci`, `npm run dev`, `npm run build` under `frontend/`. GitHub Actions installs locked dependencies, tests, builds the relative-path frontend and deploys only its static output to Pages.

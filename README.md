# SceneFlow AI Studio

SceneFlow turns footage into an edited MP4 on your Windows PC. The installer includes a practice film, an interactive editing tutorial, and the tools to export it. You can make your first video offline.

**[Download SceneFlow 0.26.1 for Windows (64-bit)](https://github.com/RorriMaesu/sceneflow-ai-studio/releases/download/v0.26.1/SceneFlow-Setup-0.26.1.exe)**  
The download is named **SceneFlow-Setup-0.26.1.exe**. If you use the [release page](https://github.com/RorriMaesu/sceneflow-ai-studio/releases/tag/v0.26.1), expand **Assets** and choose that same EXE. The installer includes Python and FFmpeg. Git and a terminal are only needed for development.

## Install and open SceneFlow

1. **Open the downloaded EXE.** In your browser, press **Ctrl + J** to find the download. You can also open **Downloads** in File Explorer and double-click the installer.
2. **Choose an install drive.** In **Install on drive**, pick a drive with at least **750 MB free**, plus space for your videos. The installer shows how much space is available. If C: is full, pick another drive, such as D: or T:. Use **Browse folders…** to choose a specific folder. Check the path under **Save in** before continuing.
3. **Select Install and open.** Wait for **Studio is ready**. A tab opens in your browser on this PC. When you see **My productions**, you’re ready to edit.
4. **To open it again tomorrow**, use the Start menu shortcut shown on **Studio is ready**, or open the Studio folder you chose and double-click **SceneFlowSetup.exe**.

The app, bundled tools, and default project, cache, and export folders go on the selected drive. If your browser is also running out of download space on C:, save the EXE to the other drive first.

## Make your first MP4

1. On **My productions**, select **Start tutorial**. Name your practice film. The tutorial supplies the shots.
2. Follow the on-screen choices. Put the train arrival first, choose a picture and a moving take, then pick a two- or four-second ending. Select **Play across the cut** to watch the result.
3. At the end, select **Open practice edit in Studio**. Your film opens at **Edit** with the choices you just made. If you change a trim, select **Save edits**.
4. Choose step **5 · Save video**, then **Create finished video**. When your saved video appears, select **Show in folder** to find the MP4 on your drive, or **Download MP4** to save a copy through your browser.

Your first film should be **six or eight seconds long and silent**. The tutorial also offers **Download practice MP4** if you just want a copy of the example. To render your own edits, use step 4.

## Start a project with your own footage

Choose **New production**, give it a name, and open **Story**. If you don’t have a planning model installed, choose **Add your first scene**. Open the scene to import a clip. In **Edit**, choose **Build from chosen clips**, adjust the timing, and save. Use **Save video** to export.

To **generate original AI footage**, choose **Make an AI shot** on **My productions**. Studio checks your graphics card, models, and export folder before offering **Generate my shot**. The guided preset targets a 16 GB-class NVIDIA GPU and a 32 GB-class PC. A fresh full model download is about 55.3 GB. The editing tutorial and imported footage work separately. [AI setup and production guide](docs/PRODUCTION_GUIDE.md#generate-your-first-ai-shot)

## TV-style multi-character cast, dialogue & expressive voices

New Autopilot productions default to **TV Dialogue & Cast** mode: the Director plans a recurring cast bible with locked visual appearances and distinct voices, writes short scene-level character banter with acting cues, mixes LUFS-balanced dialogue/music/SFX with smooth sidechain ducking, and burns in speaker-labeled subtitles.

To enable full TV audio with zero manual configuration, open **Setup & downloads** and select **Set up TV audio (one click)**. Studio automatically downloads the verified, SHA-256-pinned **Expressive voices** (`Qwen3-TTS-12Hz-1.7B-CustomVoice`), **Music**, and **Sound effects** packs, sets up isolated local runtimes, and runs each GPU sample test for you. (Model weight files are downloaded on demand rather than stored directly in Git due to GitHub's 100 MB file limit.)

## Bring a project from an older installation

1. **In the old Studio**, open the project, expand **Video settings & advanced controls**, and select **Download project backup**. Older versions show **Back up** followed by **Download bundle**. For a whole show, select it in the production library and choose **Download whole production backup**.
2. **In the new Studio**, go to **My productions → Open a project backup**. Choose the downloaded **ZIP** and leave it zipped.
3. Review the title, destination, and free space. Choose **Open restored copy**. If you free space while the review is open, choose **Recheck space**. The restored project opens as a separate, paused copy.

## If you get stuck

| What you see | What to do |
|---|---|
| The installer finished, but no browser tab appeared | In the launcher, choose **Copy sign-in link**. Paste it in a browser on the same PC. The link works once and expires after ten minutes. Reopen the launcher for a fresh link. |
| Studio is asking to connect | Open **SceneFlowSetup.exe** in your installed Studio folder. Use the browser tab or sign-in link it gives you. |
| The new installation looks empty | Open the original installation to find your projects. Use the backup steps above to bring over the ones you want. |
| You see a preview but can’t find the finished movie | Open **5 · Save video** and choose **Create finished video**. When the export appears, select **Show in folder**. |
| Windows lists an unknown publisher | This release is unsigned. Check that you downloaded it from this repository’s release page. The matching SHA-256 checksum is listed under **Assets**. |

[More troubleshooting](docs/TROUBLESHOOTING.md) · [Editing, sound, and advanced production](docs/PRODUCTION_GUIDE.md) · [Release evidence](docs/EVIDENCE.md)

## Development

Use an isolated Python environment and set `PYTHONPATH=backend` and `STUDIO_ROOT` to a disposable folder. Install `backend/requirements-lock.txt` and put FFmpeg and FFprobe on the path for media tests. Run `python -m pytest backend/tests -q` from the repository root. In `frontend/`, run `npm ci`, `npm test`, and `npm run build`. Use `npm run dev` for local frontend development.

The Pages workflow tests and deploys the browser interface. The Windows release workflow builds and opens the offline installer before publishing it. [Signing a Windows release](docs/WINDOWS_SIGNING.md)

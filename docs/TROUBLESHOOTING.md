# Troubleshooting and recovery

## Installation and opening

Open the **SceneFlow-Setup** EXE from the latest release for a new installation. Use **Install on drive** to see how much space each drive has, or **Browse folders…** to pick a specific folder. Check the **Save in** path before choosing **Install and open**. The app needs at least 750 MB free. Allow additional room for videos. If setup cannot use your selection, choose a different writable folder or drive. **Open setup log** gives the details if you need help.

If the browser closes, reopen the Start menu shortcut shown by the installer or **SceneFlowSetup.exe** in your Studio folder. If the browser never opens, use **Copy sign-in link** on the launcher's **Studio is ready** screen, paste it into your browser's address bar and press Enter. Create another link if ten minutes have passed.

If a delivered file is missing, run the full installer for the same release and select that installation. Setup can restore missing files. If a shipped app file was changed, install a separate copy and bring across the projects you want. Keep the old folder until you have saved any projects, exports, source material and separate downloads you need elsewhere.

## Connection and missing projects

### Reopening after an interrupted application update

Open the affected Studio from its usual shortcut. If an update stopped while replacing program files, Studio restores the previous release from its local update backup before opening your projects.

An interruption early in an update from 0.24 can leave the older launcher in place. If it says the previous update needs attention, close the setup window, run **STOP_STUDIO.bat** in that Studio folder, then open PowerShell in the same folder and run this command. It uses that installation's bundled Python and saved update journal.

```powershell
.\tools\sceneflow-base\python.exe -B .\backend\apply_update.py --root . --recover
```

When the command finishes successfully, open **START_STUDIO.bat** in the same folder.

### Finding an existing project

If your list looks empty, read the Studio folder on **My productions**. A second installation has its own projects. Reopen the older Studio from its folder, open the project and expand **Video settings & advanced controls**. Choose **Download project backup**. On an older version, choose **Back up** with the project name and then **Download bundle**. In the destination Studio, select **Open a project backup** from **My productions**, then choose the downloaded ZIP.

To use another browser on this PC, open **Settings** in the connected browser. Choose **Create a connection link** and paste the link into the other browser. It works once and expires in ten minutes.

You can practice in the tutorial while disconnected. **Open practice edit in Studio** needs a connected browser. The example and its export work with the included tools. Optional AI generation has separate model and service setup under **View folders and optional tools**.

## The first AI shot is waiting

Open **Make an AI shot** from **My productions**. Under **See readiness checks**, read the result for the local engine, the graphics card, the models, memory and the export folder. If ComfyUI is already running, enter its local address in the guide. If Studio shows missing files, compare the indicated folder and filenames with the ComfyUI installation you actually started. After changing the installation, check again.

If a model transfer stops, choose **Resume model download**. The guide verifies the finished files before ComfyUI can use them. If a file already in the models folder differs from the reviewed publisher version, the guide identifies that path so you can decide which copy to keep.

A compatible graphics card can still be busy, and available Windows memory can change after the check. The progress screen reports the current wait reason. Save and close any memory-heavy app you have finished using, then leave the Studio agent running. The queue checks again automatically. If another program is generating a video, let it finish. Switching browser tabs is safe. A saved starting image can be reused when a later stage is retried.

## Waiting jobs

Read the queue explanation: review, pause, outside ComfyUI work, loaded Ollama sessions, memory headroom or drive space. External work is observed without interruption.

Refresh Model Library after model/node changes. Ready establishes required files, nodes and mappings. Generation verified additionally records a successful output and its measured preset.

Pending edits affect only related jobs. Active edits create revisions while the running attempt keeps its original inputs. Previous takes remain in the inspector; selecting a video restores its associated starting still.

## Uncertain submissions

The agent reconciles the original prompt ID and Studio job metadata against ComfyUI queue/history before retrying. When neither establishes what happened, the job needs attention. Inspect backend evidence before explicitly retrying.

Cancellation uses the verified backend's atomic per-job endpoint after checking Studio ownership. It never falls back to global interrupt. Earlier takes remain available. A result finishing during cancellation is preserved as an unselected take.

## Export

Run Settings → Readiness check. Add portable FFmpeg/FFprobe under tools/ffmpeg if missing. Exports verify source hashes, paths, trims, dimensions, duration and audio policy. Changed source bytes require restoration or a new import.

Save your edit and any pending captions before exporting. Changing the saved picture, audio or included captions can make an older MP4 show **Earlier saved edit**. Choose **Create finished video** to render the current version. For captions from a trimmed recording, select its placement and check the source and edit times before recognition.

After restart, a recorded owned export worker is verified and stopped before retrying the frozen export. Unconfirmed ownership requires attention. Re-executing a completed attempt reuses its asset.

## Vision advice

Inspect the actual media. Model scores and confidence are advisory. Testing found perfect scores paired with regeneration advice, including a result with no issues. Contradictory advice is flagged for human review. Approve the exact asset to override automated recommendations.

Disable AI QA to continue with technical checks. A vision model is optional; large models are never installed automatically.

## Storage

Keep runtime storage and temporary files on the project drive. Model loading and synchronous test writes can contend for the same drive; testing slowed while the full film was generating.

Back up before filesystem maintenance. Restore creates a separate paused copy. Retain failed-restore quarantine folders until inspected. Older takes and model weights are not deleted automatically.

Private logs live in logs/. Downloadable diagnostics exclude prompts, conversations, pairing codes, session tokens and raw logs. Ticket values are redacted from application logging.

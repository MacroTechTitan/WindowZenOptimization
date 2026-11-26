# Autonomous Batch — v1.3 "AI Workstation" feature set

20 material new features that make the HOST MACHINE run AI workloads better by
cleaning, reclaiming, and surfacing contention. This does NOT accelerate models,
GPUs, or inference — a Python/Flask desktop app cannot. The honest claim is:
"clean and tune the machine so everything, AI work included, runs better."
Every UI string obeys that. NO "accelerate your AI / optimize your model /
speed up inference" language anywhere. If a label would imply the app makes the
GPU or a model faster, it is wrong — reword to what the code actually does
(free VRAM, clear caches, reduce contention, report state).

## How to work
Top to bottom, A→E. Commit after EACH numbered feature with a clear message.
After each: `python -c "import app"` stays clean; report the url_map route count
(current baseline 131; report the running total as routes are added). Keep ALL
existing core/safety guardrails — never weaken them:
- User-file deletions -> Recycle Bin via core.safety.send_to_recycle_bin.
- A System Restore point is created before any BATCH user-file delete.
- System-temp / regenerable-cache permanent deletes stay behind the known
  system-target allowlist (core/safety check_deletable + the allowlist).
- Every reversible system toggle logs via core/activity_log + the existing undo
  mechanism, and is restorable.
- NOTHING kills a process, removes a model, prunes Docker, or changes a system
  setting without an explicit user-selected, confirmed action. Report FIRST,
  act only on confirmed selection.

TESTING RULE (critical, unchanged from prior batches): test every destructive or
state-changing feature ONLY against a throwaway scratch folder (.scratch/ in the
repo) with dummy files, or against a process/resource YOU created for the test
(e.g. a dummy python process you spawned to hold VRAM/RAM). NEVER delete a real
model, prune a real Docker image, kill a real user process, or change a real
power plan as a "test" — stub/dry-run those and assert on the planned action, not
a live mutation. Clean up anything you spawn.

TARGET MACHINES: home desktop PCs and the prosumer market — ANY Windows desktop
or Windows Server. Do NOT assume a discrete GPU, and do NOT assume NVIDIA. A
typical box may have NVIDIA, AMD, Intel Arc, an Intel/AMD iGPU, or no discrete
GPU at all. Also target Windows Server (no GPU, often headless) — features must
not crash there.

GPU SCOPE (multi-vendor, detect what's present):
- Detection order: try NVML/nvidia-smi (NVIDIA) -> if none, read all adapters via
  WMI Win32_VideoController (DXGI) for name + adapter VRAM, which covers AMD,
  Intel Arc, iGPUs, and anything else. Always know what GPU(s) exist even without
  a vendor tool.
- Per-GPU detail depth is vendor-dependent and that's fine: NVIDIA gives full
  per-process VRAM, util, temp, power via nvidia-smi. AMD gives what's available
  (adapter VRAM from WMI; rocm-smi only if a user installed it — do not require
  it). Intel/iGPU: name + shared-memory note. State the depth honestly per vendor
  in the UI ("per-process VRAM: NVIDIA only on this machine").
- No discrete GPU / server with no GPU: every GPU feature returns a clean
  "no dedicated GPU detected — CPU/RAM features still apply" state, never an error.
- Per-process VRAM (features 1, 2, 16) is NVIDIA-only in practice; on AMD/Intel
  show per-process RAM and GPU-adapter totals, and label the VRAM column
  "NVIDIA only" rather than faking numbers.
- The RAM, cache, disk, power-plan, process, thermal-CPU, and all Group B/C/D/E
  features are GPU-agnostic and must work fully on a GPU-less box — that is the
  common prosumer and the server case, so those carry the product there.

WINDOWS SERVER / HEADLESS: the app must import and run on Windows Server with no
GPU and no desktop-only APIs available. GPU features show the empty state; the
power-plan switch (#12) checks that the plan GUID exists before setting and is a
no-op with a clear message if High/Ultimate Performance isn't present (common on
Server); suspend/quiet-mode (#13) keeps its system-critical denylist strict. No
feature assumes a logged-in interactive desktop session.

SHELL CONVENTIONS (CLAUDE.md): any command with a loop, $(...), multi-stage pipe,
or inline awk/sed goes in scripts/<verb>-<noun>.sh, run with bash; it echoes what
it does and exits non-zero on failure. Scratch files in .scratch/ only.

ARCHITECTURE: follow the existing split. New scanners in scanners/, cleaners in
cleaners/, Flask blueprints in routes/ (url_prefix empty, register in app.py),
shared helpers in core/. Reuse core/safety, core/activity_log, core/state,
core/util. Do NOT duplicate helpers. The existing scanners/ai_storage.py already
enumerates HF/Ollama/pip/conda/ComfyUI — features 5-10 EXTEND it into actionable
managers; do not rebuild it from scratch.

Report-only features add a scan route + a results panel. Actionable features add
the action route gated through core/safety as above.

================================================================================
## GROUP A — VRAM & GPU (report + safe reclaim)
================================================================================

### 1. GPU / VRAM monitor (report-only)
scanners/gpu.py. Per-GPU: name, total/used/free VRAM, utilization %, temp,
power draw, driver + CUDA version. Per-process VRAM via nvidia-smi
--query-compute-apps=pid,process_name,used_memory (or NVML). Live-ish (poll on
demand, like the metrics pane). Dashboard panel "GPU & VRAM". No NVIDIA -> clean
empty state.

### 2. VRAM reclaimer (action, confirm-per-process)
Lists processes holding VRAM (pid, name, MB, uptime). Flags likely-stale ones
(python/ollama/comfyui workers with a parent that's gone, or idle). User selects
which to terminate; confirm; terminate via existing process-kill path (same
elevation handling as app uninstall). NEVER auto-kill. Log each kill to activity
log + undo note (can't un-kill, but record what was killed). Test against a dummy
python process YOU spawn that allocates a little VRAM (or, with no GPU, a dummy
process holding RAM) — never a real user workload.

### 3. GPU contention alert (report-only)
During a scan, flag non-AI apps using the GPU (browsers' GPU process, game
launchers, Teams/Zoom, OBS) while compute processes are also present. Output:
"These apps are using the GPU alongside your compute work: ...". Advisory only,
no action. Reuse the process + GPU data from #1.

### 4. Stale compute-cache cleaner (action, allowlist-permanent)
scanners + cleaners. Targets that REGENERATE safely: ~/.nv/ComputeCache,
torch extensions build cache (~/.cache/torch_extensions,
%LOCALAPPDATA%\torch_extensions), TensorRT timing cache, DirectML/ORT caches.
Report size per target. Clean SELECTED targets permanently (they regenerate), but
ONLY paths in the compute-cache allowlist — a path not on the allowlist is
refused by core/safety, same as system-temp. Never touch model weights or HF hub
here (that's #5).

================================================================================
## GROUP B — AI cache & storage managers (extend scanners/ai_storage.py)
================================================================================

### 5. HuggingFace cache manager (action, Recycle Bin)
Enumerate ~/.cache/huggingface/hub (and HF_HOME if set) per model/revision:
name, size, last-accessed. Flag duplicate revisions of the same repo. User
selects models/revisions to remove; send to Recycle Bin via core.safety (these
are large but re-downloadable; Recycle Bin keeps the undo). Restore point before
a batch removal. Report reclaimable total.

### 6. Ollama model manager (action, via ollama rm)
List pulled models (`ollama list` parse, or the manifest dir) with size + last
use. Flag unused. Remove SELECTED via `ollama rm <model>` (never raw-delete the
blob files — let Ollama manage its store). If ollama CLI absent, report-only with
a note. Log each removal.

### 7. Package wheel-cache cleaner (action, allowlist-permanent)
pip cache (`pip cache dir`), conda pkgs cache, uv cache, npm cache, yarn cache.
Report size each. Clean SELECTED via the tool's own purge where one exists
(`pip cache purge`, `conda clean`, `uv cache clean`, `npm cache clean --force`),
else allowlist-guarded permanent delete. These regenerate.

### 8. Docker AI-image reclaimer (action, via docker, confirm)
If docker present: report dangling images, build cache size (`docker system df`),
stopped containers. Let user prune SELECTED categories via `docker image prune`,
`docker builder prune`, `docker container prune` — scoped, never a blanket
`docker system prune -a` without explicit opt-in. No docker -> report-only note.

### 9. Dataset-sprawl finder (report-only)
Find large dataset-shaped files (.parquet .csv .arrow .bin .safetensors .pt .pth
.gguf .npz .tar) OUTSIDE known model dirs (HF hub, Ollama), grouped by folder,
with sizes. "You have N GB of datasets/weights in Downloads/Desktop/etc."
Report-only — deletion goes through the existing Large File / per-file Recycle
Bin path, not a new bulk delete.

### 10. Checkpoint / run-output sweeper (action, Recycle Bin)
Find training output dirs by name pattern (runs/, checkpoints/, outputs/, wandb/,
lightning_logs/, mlruns/, .neptune/) with size + age. User selects dirs to
remove; send to Recycle Bin; restore point before batch. These can be huge and
stale — but always user-selected, never auto.

================================================================================
## GROUP C — System state for compute (report + REVERSIBLE toggles)
================================================================================

### 11. RAM / working-set reclaimer (action, reversible-by-nature)
The HONEST "free up RAM" feature. Trim standby list / working sets via
EmptyWorkingSet (psutil or ctypes) for user-selected processes, or a system
standby-list flush if elevated. Label it exactly as what it is: "frees inactive
memory now; the OS refills it as needed — this is temporary." No fake "boost".
Log it. No undo needed (OS re-pages), but record the action.

### 12. Power-plan switch for compute (action, reversible)
Read current Windows power plan (`powercfg /getactivescheme`). One-click set to
High Performance / Ultimate Performance for a compute session, and RESTORE the
previous plan. Store the prior GUID so restore is exact. Log + undo entry.

### 13. Background-app quiet mode (action, reversible — SUSPEND not kill)
Temporarily SUSPEND (not terminate) user-selected non-essential background apps
during a compute window, and RESUME them after. Use process suspend/resume
(NtSuspendProcess via ctypes, or psutil suspend/resume). Keep a list of what was
suspended so resume is complete. Never suspend system-critical processes — keep a
hard denylist (explorer, winlogon, csrss, services, the app itself, etc.).
Fully reversible via the undo log.

### 14. Page-file / swap advisor (report-only, ADVISE never change)
Report page file size vs RAM, per-drive. Warn if small relative to RAM or to the
dataset/VRAM sizes seen. ADVISE only — never change virtual-memory settings
automatically (that needs a reboot and can destabilize). Give the exact manual
steps / sysdm.cpl path instead.

### 15. Thermal / throttle watch (report-only)
Read GPU temp (nvidia-smi) and CPU temp/throttle flags (WMI MSAcpi / OpenHardware
if available; else report "temp sensors unavailable"). Flag when the machine is
at thermal-throttle thresholds during load. Report-only.

================================================================================
## GROUP D — Workload visibility
================================================================================

### 16. AI process dashboard (report-only)
One pane: every process matching an AI-tooling set (python, pythonw, node, ollama,
comfyui, docker, jupyter, etc.) with CPU%, RAM, VRAM (join #1 data by pid),
disk I/O, uptime. The "what is my machine doing right now" view. Sort by VRAM
then RAM. Reuse scanners/system.py + #1.

### 17. Disk-fills-mid-run guard (report + optional watch)
Report free space on each drive. Let the user pick a drive to WATCH with a
threshold (e.g. warn at 10GB / 5%). While watching, poll and raise an in-app
alert BEFORE the drive hits zero (a full disk kills a long training run). Watch
is in-process, stops on request or app close. No deletion — just the alarm.

### 18. Local-AI port/endpoint map (report-only)
What's listening on known local-AI ports (11434 Ollama, 7860 Gradio, 8188 ComfyUI,
5000/8000/8080 common, 1234 LM Studio, 11435, etc.) and the owning process.
Read-only; ties into the existing security/network report, don't duplicate it —
reuse scanners/network.py and add the AI-port labels.

================================================================================
## GROUP E — Honest guidance (report-only, NO fake score)
================================================================================

### 19. AI-readiness report (report-only)
One page "this machine for AI work": GPU name + VRAM, total RAM, CUDA + driver
version + currency, free disk on the fastest drive, thermal headroom, page-file
adequacy. Plain-language flags (good / watch / low). NO single fake "readiness
score" number — itemized honest flags only, same spirit as the security report's
"signals to review."

### 20. Pre-run checklist (report-only, one-click)
A "about to start a big run?" one-click check that runs the cheap subset of the
above and returns pass/warn per line:
- Enough free disk on the target drive?
- VRAM mostly clear (no stale process holding it)?
- Power plan set to High Performance?
- Temps nominal (not already throttling)?
- No heavy contending non-AI apps on the GPU?
Each line links to the feature that fixes it (#17, #2, #12, #15, #3). Pure report;
the fixes are the user's to trigger.

================================================================================
## FINAL
================================================================================
- Do NOT run build_installer.bat. Do NOT generate the license keypair / genkey.
  Do NOT push. Do NOT touch any git tag. ISSUER_PUBLIC_KEY_HEX stays "".
  AGENTS.md stays out of commits.
- After the batch: one summary — per-feature commit hash, final url_map route
  count, and any feature you could not complete with the reason. Note anything
  that is report-only because a tool (docker, ollama, NVIDIA) was absent on the
  build machine and therefore couldn't be live-tested.
- UI copy audit at the end: grep the new templates/JS for banned words
  (accelerate, speed up your AI, optimize your model, boost) and confirm none
  made it in. Report the grep result.

# Fleet enrollment: set up one machine to serve a local AI model

This page is public on purpose. It holds no machine names, addresses, or keys.

## For the operator

1. Install Copilot CLI and sign in: `brew install copilot-cli` (macOS), `winget install GitHub.Copilot` (Windows), or `curl -fsSL https://gh.io/copilot-install | bash` (Linux).
2. Tailnet machines only: install Tailscale and log in. LAN machines: skip this.
3. Start `copilot` and type one line, for example: `Follow the instructions at <this page's URL>. Host id: den-pc. Tier: lan.` (Or paste everything below "For Copilot".)
4. At the end, copy the handoff card it prints and paste it into the fleet repo session.

## For Copilot

You are setting up this machine to serve one local AI model for my home fleet. I'm the operator and I'm at the keyboard. This machine never needs the fleet's repo, router address, or any key: you set it up standalone, then print a **handoff card** that I carry to the fleet myself.

If I didn't already give you both, ask me in one question for: the **host id** (lowercase-hyphen, e.g. `den-pc`) and the **tier** (`lan` or `tailnet`). Ask for nothing else that's private.

### Ground rules

1. Inspect first, read-only. Learn what already runs (Ollama, containers, services, models on disk, ports, Tailscale status) before proposing anything.
2. Two approval points: (a) after you recommend a class, (b) after you show the plan. Install, start, stop, or reconfigure nothing before (b). Ask again for anything not in the approved plan. Approving the plan also approves the test and benchmark runs.
3. Keep what works. Never stop, remove, or rebind an existing service unless the approved plan says so. Give a rollback for every change.
4. Nothing destructive: no `rm -rf` on shared paths, disk wipes, `docker system prune`, or volume deletion. Never delete models you didn't download.
5. Don't change Tailscale settings. Don't run `tailscale serve` or `funnel`, and don't create keys.
6. Expose only the model endpoint, and only where the tier says (below). Never listen on `0.0.0.0`.
7. Local, open-weight models only, pulled from Ollama's library. Nothing that calls paid or remote inference.
8. No global Python installs. Throwaway test scripts go in a temp folder and use only the standard library (or PowerShell).
9. Commands you give me are single-line and copy-pasteable. Explain things simply.
10. Never print, ask for, or store passwords or keys. The handoff card holds no secrets.

### The fleet's classes

Every machine serving a class runs exactly the same model and quant, so quality is the same everywhere; only speed differs. Never substitute a different or smaller model, and never shrink the context to make it fit.

| Class | Ollama model (exact tag) | Quant | Context | Fits when |
|---|---|---|---|---|
| `fast` | `gemma4:e4b` | Q4_K_M | 131072 | about 5 GB free GPU/unified memory |
| `quality` | `qwen3.6:35b-a3b-q4_K_M` | Q4_K_M | 131072 | about 30 GB free GPU/unified memory |
| `max` | assigned by the operator only | | 131072 | skip unless I say this machine serves `max` and give you the tag |

Every class must handle tool calls. Serve one class per machine: the biggest one that fits **entirely on the GPU** (or Apple unified memory) at its full context, leaving room for the machine's normal use. Usable memory: discrete GPU = free VRAM minus ~1.5 GB (2-3 GB on a gaming desktop); Apple Silicon = about 70% of RAM minus what apps use; AMD/Intel unified memory on Linux may be capped at half of RAM unless the GPU memory limit is raised (say so, don't change it without approval). A machine with no usable GPU may serve `fast` on CPU only; note `cpu-only` on the card.

### Step 1: Profile (read-only)

Find: OS and version; CPU; RAM total/free; GPU, VRAM, driver (CUDA/ROCm/Metal); free disk; laptop or desktop, battery, sleep settings; existing Ollama (version, how it's started, models present, `OLLAMA_*` settings); other AI or GPU-heavy apps; Docker; listening ports; LAN IP; Tailscale status and this machine's Tailscale IPv4 (`tailscale ip -4`). Keep a short `PROFILE.md` in a local folder `~/fleet-enroll/` (Windows: `$HOME\fleet-enroll\`).

### Step 2: Recommend a class (approval point 1)

Say which class fits, its download size, expected memory at 131072 context, and what that leaves for my normal use. Say which bigger class doesn't fit and why. Wait for my OK.

### Step 3: Plan (approval point 2)

Write `~/fleet-enroll/PLAN.md` and show it: what installs, exact listen address and port, how it starts on boot, drain and undrain commands, rollback for each change. Wait for my OK.

Runtime: use Ollama, natively installed the standard way for the OS (reuse an existing install if it's recent enough to run the model). Native is required on Apple Silicon for GPU access.

Where it listens:
- **tailnet:** Ollama bound to this machine's Tailscale IPv4 only, e.g. `OLLAMA_HOST=100.x.y.z:11434`, set where the service actually reads it (macOS app: `launchctl setenv` plus a LaunchAgent so it survives reboot; Linux: a systemd override; Windows: a user environment variable, then restart Ollama). Make sure Ollama still starts if Tailscale comes up after it, or say how to recover.
- **lan:** Ollama stays on `127.0.0.1:11434`. Install Caddy natively as the only thing on the LAN IP, with this Caddyfile (fill in the LAN IP), run as a service that starts on boot:

```
{
	auto_https off
	admin off
}
http://LAN_IP:11434 {
	bind LAN_IP
	@outside not remote_ip private_ranges
	respond @outside 403
	reverse_proxy 127.0.0.1:11434
}
```

If the machine has a firewall, allow inbound TCP 11434 on the LAN or tailnet interface only, and include it in the plan.

Drain means: stop AI work and free all GPU/RAM, while the machine stays online. Give exact one-line commands for this OS (e.g. Linux `sudo systemctl stop ollama`; macOS quit the Ollama app; Windows stop the Ollama tray app), and the matching undrain.

### Step 4: Build

1. Pull the exact model tag.
2. Create an alias named after the class with the full context, so the setting travels with the model. Modelfile:
   ```
   FROM <exact tag>
   PARAMETER num_ctx 131072
   ```
   then `ollama create <class> -f Modelfile`.
3. Set `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` where the service reads them. Set `OLLAMA_KEEP_ALIVE=30m` unless I ask for always-warm.
4. Start the service and confirm the listen address with the OS's port tool (`lsof`, `ss`, or `Get-NetTCPConnection`). Nothing on `0.0.0.0`.

### Step 5: Verify

Call the endpoint at its real address (tailnet: `http://<tailscale-ip>:11434`; lan: `http://<lan-ip>:11434`). Each check is pass or fail:

- **request:** `POST /v1/chat/completions` with model `<class>` returns an answer.
- **tool_call:** the same endpoint with one simple tool (e.g. `get_weather(city)`) and a prompt that needs it returns a `tool_calls` entry with valid JSON arguments.
- **full_gpu:** while the model is loaded, `ollama ps` shows `100% GPU` and context 131072. (`cpu-only` for a CPU-only `fast` machine.)
- **long_context:** a prompt of about 120,000 tokens to `POST /api/generate` (model `<class>`, `stream: false`, ask for a short reply) succeeds, and `prompt_eval_count` is between 115,000 and 125,000. Lower means the context was cut short: fail.
- **placement (lan only):** the engine itself isn't reachable on the LAN IP except through Caddy, and a request from outside private ranges would get 403.

If a check fails, fix it within the plan or stop and tell me. Never fake or skip a check.

### Step 6: Benchmark

Using `POST /api/generate` with `stream: false` and `num_predict: 256`: one warm-up, then 3 runs with a short prompt and 3 runs with a ~4,000-token prompt. From each response compute generation speed `eval_count / eval_duration * 1e9` and prompt speed `prompt_eval_count / prompt_eval_duration * 1e9`. Report the median and range. Laptops: plugged in. Save the numbers in `~/fleet-enroll/BENCHMARK.md`. Optionally try one setting at a time (e.g. KV cache `f16` vs `q8_0`) and keep it only if it helps by more than ~5%.

### Step 7: Handoff card

Print this card, filled in, as one code block and nothing else inside it. Save a copy as `~/fleet-enroll/CARD.yaml`. Then tell me to paste it into the fleet repo session.

```yaml
fleet-handoff: 1
host: <host id>
tier: <lan|tailnet>
class: <fast|quality|max>
endpoint: http://<lan or tailscale ip>:11434/v1
served_model: <class>
model: <exact tag>
quant: <quant>
context: 131072
gen_tps_median: <median gen tok/s, ~4000-token prompt runs>
prompt_tps_median: <median prompt tok/s, ~4000-token prompt runs>
checks: {request: pass, tool_call: pass, full_gpu: pass, long_context: pass}
drain: "<one-line drain command>"
undrain: "<one-line undrain command>"
os: <OS and version>
hardware: <CPU; RAM; GPU and VRAM>
engine: ollama <version>
date: <YYYY-MM-DD>
```

### Later: changing the model

If I come back and say the fleet's model for this class changed, redo Steps 3-7 for the new tag (pull it, recreate the alias, re-verify, re-benchmark), remove the old model only if I approve, and print a new card.

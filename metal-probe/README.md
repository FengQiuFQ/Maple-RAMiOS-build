# Public Metal offscreen probe

This tool uses the system `MTLCreateSystemDefaultDevice()` and public Metal APIs. It has no board IDs, platform driver libraries, firmware, private headers, device captures, or signing modifications. The source is shared by the arm64 iOS 18 executable, the iOS simulator executable, and the macOS executable.

The existing HakiOS probes at `iidamie/hakios-device-ace6@31c961e43d9cef6e04c7d0930211f7b999531fd8/gpu/metal-draw-probe.mm` were inspected before implementation. Their NativeBridge entry, device-specific ABI, service selection, and AIR fixtures are specific to that driver stack. This independent probe obtains the registered system device and loads only its own compiled shader library.

## Workload and output

- 640 by 360 RGBA8Unorm private render target, one fullscreen triangle, one vertex shader and one fragment shader. The fragment shader produces a tiled eight-color pattern that changes with the frame token.
- Before timing, draw token seven, wait for completion, blit to a shared buffer, and compare every pixel channel with the CPU reference. The final timed token has a different pattern.
- Render 16 warmup frames, then 120 measured frames with at most three command buffers in flight. Each uses a real render pipeline and completion handler. The measured command buffers contain rendering only. They contain no pixel readback, and logs are held in memory until sampling ends.
- After timing completes, use a separate blit command buffer and compare the final frame's entire pixel array.
- JSONL includes the actual GPU name, OS, source revision, all warmup and measured samples, command status, completion confirmation, both readback results, errors, and min/mean/P50/P95/P99/max.
- `gpu_ms` comes from `GPUStartTime` and `GPUEndTime`. Zero or absent timestamps produce `null` and zero timing samples rather than an invented GPU duration.
- `commit_to_completion_ms` includes queueing and host callback scheduling. `host_callback_interval_ms` is the difference between completion-handler timestamps. `gpu_completion_interval_ms` uses the command buffers' GPU end timestamps. These are offscreen command timings. The probe creates no drawable and measures no panel refresh, screen FPS, touch latency, display latch, or dropped display frames.
- The full measured interval excludes shader/pipeline creation, readback commands, pixel comparison, and JSON serialization. The sample count and fixed workload must match when comparing runs.

Exit code zero means render command buffers completed and both full pixel checks passed. Exit code 2 means the system returned no Metal device. Other nonzero exit codes identify a probe failure in the JSONL error event.

## Build on macOS with Xcode 16.4

```sh
export DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer
bash build.sh
python3 ci-validate.py
```

The script uses the official iPhoneOS/iPhoneSimulator/macOS SDKs and Metal compiler from the selected Xcode. `out/ios-arm64/metal-probe` targets iOS 18.0 and later. `out/ios-arm64/probe.metallib` is its shader library. `out/toolchain.txt` records Xcode, compiler, SDK versions, source revision, and source SHA-256 values. `build-version.txt` records the Mach-O platform and minimum OS.

The CI workflow selects Xcode 16.4 on a `macos-15` runner, builds all three targets, creates a fresh iOS 18.5 simulator, and executes the simulator and macOS probes. Each execution has a separate JSONL log and stderr log. `validation.json` states `passed` or `no_metal_device` for each environment. A runner with no exposed GPU supplies build validation and the actual no-device result; it supplies no GPU benchmark result. Simulator/macOS results describe those environments and are separate from physical iOS results.

## Run on iOS

The arm64 Mach-O executable and matching metallib need a working iOS 18 or later development execution environment, normal platform signing/provisioning, and a system Metal device backed by the installed graphics stack. The tool requests no private entitlement and changes no signing checks. Install/sign through the project's normal development mechanism, then run in the directory containing both files:

```sh
./metal-probe "$PWD/probe.metallib" > metal-probe.jsonl 2> metal-probe.stderr.txt
```

The process prints the buffered report when the run ends. Preserve both output files and the build manifest. Physical execution, the reported GPU identity, successful pixels, and device performance must be established separately on each target.

## Public API references

- [Render primitives with a render pipeline](https://developer.apple.com/documentation/metal/using-a-render-pipeline-to-render-primitives)
- [MTLCommandBuffer](https://developer.apple.com/documentation/metal/mtlcommandbuffer)
- [GPUStartTime](https://developer.apple.com/documentation/metal/mtlcommandbuffer/gpustarttime)
- [GPUEndTime](https://developer.apple.com/documentation/metal/mtlcommandbuffer/gpuendtime)
- [addCompletedHandler](https://developer.apple.com/documentation/metal/mtlcommandbuffer/addcompletedhandler(_:))

License: MIT.

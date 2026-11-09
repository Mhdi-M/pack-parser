# GUI performance comparison

Date: 2026-11-09

The regression was measured twice with the same reference pack and the same
offscreen viewer loop: once at the last committed revision before the fix
(`4349588`) and once from the packaged `Pack Parser.exe` after the fix. Each
scenario advances 40 frames with `Viewer.set_frame()`; no window is painted, so
the numbers compare the data/decoding work the GUI performs for that tab.

Reference pack:

```
D:\20260910-110008-CCRS-veh2-2ton-40kph\ADAS_20260910-110103_209_0.pack
```

## Results

| Scenario | Before (ms/frame) | After, packaged exe (ms/frame) | Change |
| --- | ---: | ---: | ---: |
| Camera | 188.868 | 25.138 | 7.5x faster |
| BEV | 149.614 | 0.135 | ~1100x faster |
| Split camera + plots | 155.078 | 0.813 | ~191x faster |
| Split camera + camera | 153.553 | 1.522 | ~101x faster |

Source-run numbers after the fix were 24.807, 0.131, 0.824 and 1.546 ms/frame;
the packaged executable is within measurement noise of the source run.

Raw logs:

- `notes/bench-baseline.txt` — HEAD `4349588`, before the fix
- `notes/bench-packaged.txt` — `Pack Parser.exe --bench`, after the fix
- `notes/bench-source.txt` — source run after the fix

## What changed

- Split view updates only the visible page in each pane. The previous code
  rebuilt two hidden CAN tables, two plot canvases, BEV/3D scenes and object
  tables on every frame.
- The viewer decodes the JPEG and refreshes only the visible center tab. Hidden
  tabs no longer decode images or rebuild tables in the background.
- `Pack` caches lanes, ego values and active events per frame; repeated reads of
  the same frame no longer re-decode channels.
- The camera homography is skipped when every drawable lane already has detector
  image-space points, and cached fallback diagnostics are reused.
- Split camera panes share the same speed-HUD position; moving the badge updates
  both panes without a full refresh.

`camera` remains the heaviest scenario because it decodes the JPEG and, on frames
where a lane has no detector-space contour, still fits the ground/camera
homography. At 25.1 ms/frame it is comfortably inside the 40 ms budget for 1x
replay; split view is no longer the bottleneck.

## Reproduce

The current source and packaged executable use the benchmark built into the
launcher:

```
py -3.12 launcher.py --bench "D:\data\drive.pack" --log %TEMP%\pack-parser-bench-source.txt
Pack Parser.exe --bench "D:\data\drive.pack" --log %TEMP%\pack-parser-bench-exe.txt
```

For the baseline, check out the old revision in a worktree and run the same
40-frame `Viewer.set_frame()` loop used by `launcher.py --bench` with the
worktree first on `sys.path`:

```
git worktree add --detach %TEMP%\pack-parser-baseline 4349588
```

The old revision's GUI is window-only and has no `--bench` entry point, which is
why the baseline was measured from its source worktree rather than by launching
the old executable.

The log contains the JSON rows and `RESULT: PASS`.

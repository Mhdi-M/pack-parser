# Samples

`.pack` recordings are not committed (see `.gitignore`). Put one here to try the
tool, then:

```powershell
py -3.12 -m packparser info samples\your-recording.pack
py -3.12 -m packparser ui samples\your-recording.pack
```

A clone works without a sample recording: `Pack Parser.exe` opens its start
screen, and `py -3.12 tools\smoke.py` verifies the code with synthetic data.

The reference recording used during development is
`D:\ADAS_20260908-084810_942_0.pack` (31,627,161 bytes, 314 frames). Tests pick
it up automatically when it exists, or when `PACK_SAMPLE` points at a pack.

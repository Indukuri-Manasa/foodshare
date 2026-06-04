# FoodBridge Hero Video

Place your optimized local hero video here as:

- `foodbridge-hero.mp4`
- `foodbridge-hero-mobile.mp4` (optional, smaller mobile version)

Recommended export settings:

- Resolution: `1280x720` or `1920x1080`
- Codec: `H.264`
- Bitrate: around `1500k` to `2500k`
- Audio: remove audio track (hero video is muted autoplay)

Recommended mobile export settings:

- Resolution: `720x404` (or similar 16:9)
- Bitrate: around `600k` to `1200k`

Example FFmpeg command:

```bash
ffmpeg -i input.mp4 -vf "scale=1280:-2" -c:v libx264 -preset medium -crf 25 -an foodbridge-hero.mp4
```

Example mobile command:

```bash
ffmpeg -i input.mp4 -vf "scale=720:-2" -c:v libx264 -preset medium -crf 28 -an foodbridge-hero-mobile.mp4
```

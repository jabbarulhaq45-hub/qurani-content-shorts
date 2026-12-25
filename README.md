# Qurani Content Shorts

Make an original vertical Quran video from a recording in a skills-enabled ChatGPT or Codex session. Each Short gets a newly coded environment, composition, type treatment, palette and motion.

## Install and start

Copy this into a chat that supports skills and has GitHub access.

```text
Install the Qurani Content Shorts skill from https://github.com/jabbarulhaq45-hub/qurani-content-shorts and start setup now. Ask me for my optional watermark, then my translation languages.
```

After installation, use **Start Qurani Content Shorts** in a new chat. You can also give all the details in one message with your upload.

- Type your channel username exactly as it should appear, or say **Skip**.
- Choose English + Urdu, English only, Urdu only, Arabic only, or type one or two other languages.
- Attach your recitation as audio or video. Include a passage reference or preferred translation if you know it.

## What happens next

The assistant listens to your recording, checks the Arabic against a second source, times the words, prepares the meanings and codes a fresh animated scene. The renderer checks the supplied text, fonts, timing and saved design history. It produces a 1080 × 1920 MP4 at 30 fps with the original recitation. Allow time for review and rendering.

The checks cannot guarantee that a source, interpretation or alignment is correct. Review the finished Arabic and translation before publishing. Design comparisons depend on available history. Use recordings and translations you have permission to share.

## Requirements

The assistant needs access to audio, dependable text sources and a code workspace with Python 3.10+, Pillow with RAQM, fontTools, suitable fonts, FFmpeg with libx264 and ffprobe. The assistant writes a new scene for each recording. See [the production guide](references/production.md) for the project format and [SKILL.md](SKILL.md) for the workflow.

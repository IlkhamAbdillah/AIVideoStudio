"""Starting text for rule files. Users are expected to edit these."""

GLOBAL_TEMPLATES = {
    "GLOBAL_RULES.md": """# Global rules

These rules apply to every project. Project rules and scene instructions can add to them but never override them.

- Keep every character, place, colour palette, lighting style, typeface and voice the same from scene to scene and from revision to revision.
- State facts only when they are correct. Check anything uncertain and list the sources in the script.
- Use only material that may be used: created for the project, supplied by the user, or licensed for reuse. Note the source and licence.
- Change only what the instruction asks for. Leave everything else as it is.
""",
    "VISUAL_GUIDELINES.md": """# Visual guidelines

- Use one consistent palette and lighting style per project, as defined in the project's visual style.
- Text on screen must be readable on a phone: high contrast, short lines, and long enough on screen to read twice.
- Keep text and important subjects away from the frame edges (at least 5% on every side).
- Use motion to explain or to guide attention, not as decoration.
""",
    "AUDIO_GUIDELINES.md": """# Audio guidelines

- Use one voice profile per narrator or character for the whole project.
- Narration comes first: music sits clearly below it and ducks under speech.
- Aim for about -14 LUFS integrated loudness, with true peaks below -1 dBTP.
- Avoid clicks: fade every cut in and out, and leave a short silence at the start and end.
""",
    "PRODUCTION_GUIDELINES.md": """# Production guidelines

- Work in this order: script, scene breakdown, narration, visuals, composition, render, check.
- Time the visuals to the finished narration, not the other way round.
- Reuse assets that already exist and still fit.
- Watch for problems before finishing: look at still frames from every scene, check the audio level, and confirm duration and resolution.
""",
    "CHARACTER_CONSISTENCY.md": """# Character consistency

- A character's face, body, hair, age, clothing and colours follow the character definition in the project.
- Clothing changes only when the script says so, and stays the same within a scene.
- Use the reference images of a character for every new picture of that character.
- Compare each new picture with the previous ones before using it.
""",
    "VIDEO_FORMAT_GUIDELINES.md": """# Video formats

- Long-form is landscape (16:9 by default). Short-form is portrait (9:16 by default).
- Never make the portrait version by cropping the landscape version. Compose each scene again: framing, text position, visual hierarchy and pace.
- In portrait, keep text and faces out of the top 12% and bottom 20%, where apps place their own controls.
- A short must make its point within the first two seconds.
- Final files are MP4 with H.264 video (yuv420p), AAC audio and the index at the start (`-movflags +faststart`).
""",
}

PROJECT_TEMPLATES = {
    "PROJECT_RULES.md": """# Project rules

Rules for this project only. They rank below the global rules and above scene instructions.

""",
    "CHARACTERS.md": """# Characters

Describe each character: name, age, face, hair, body, clothing, colours, manner. Put reference pictures in this folder.

""",
    "ENVIRONMENTS.md": """# Environments

Describe each place: layout, materials, colours, light, time of day. Put reference pictures in this folder.

""",
    "VISUAL_STYLE.md": """# Visual style

Describe the palette (with hex codes), lighting, typography, illustration or footage style, and animation style.

""",
    "NARRATIVE.md": """# Narrative

Describe the audience, language, tone, point of view, structure and narration style.

""",
    "SCENE_INSTRUCTIONS.md": """# Scene instructions

Directions for individual scenes, for example "Scene 4: wide shot, dusk, no dialogue". They may not contradict the rules above them.

""",
}

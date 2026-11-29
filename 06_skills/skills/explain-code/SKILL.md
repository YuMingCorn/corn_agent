---
name: explain-code
description: Explain what a source file in the workspace does. Use when the user asks to explain, summarize or review a code file.
---
# Explain a code file

1. Read the file with read_file. Do not guess its content.
2. If the file imports another local file and the answer depends on it, read that file too. Read at most two extra files.
3. Answer in this structure:
   - Purpose: one sentence.
   - Main parts: at most five bullets. Each bullet names one function or class and says what it does.
   - Things to watch: risks or unclear parts. Write "none" if there are none.
4. Keep the answer under 150 words. Write names exactly as they appear in the code.

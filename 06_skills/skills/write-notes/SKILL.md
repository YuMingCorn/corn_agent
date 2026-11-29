---
name: write-notes
description: Write study notes to a Markdown file with a fixed template. Use when the user asks to take notes, write notes, or save a summary to a file.
---
# Write study notes

1. Read the template with read_file, path skills/write-notes/template.md.
2. Collect the facts from this conversation, or read the files the notes are about. Do not invent facts.
3. Fill in every section of the template. Replace each placeholder in curly braces. Keep each bullet to one sentence.
4. Save the result with write_file to notes-<topic>.md in the workspace folder. Use a short topic in lowercase letters and hyphens, for example notes-permissions.md.
5. Never write into the skills folder. It is read-only.
6. Tell the user the path of the file. If the write was denied, say so, and do not retry it.

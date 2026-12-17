# Attachments: images and documents in your messages

Decided with the user on 2026-12-18 (grilling, 16 questions). Speed matters, but quality does not drop: no e2e runs and no new test suites beyond a few unit tests for conversion and sandbox; **every UI change is screenshotted and looked at before it is reported.**

## What the user gets

1. **Where:** an attach control on all four places you type:
   - the new-project prompt;
   - intake's "Anything else?" notes;
   - the follow-up / change-request chat box;
   - the note on a signal or approval answer (e.g. Continue with a note).
2. **How:** a paperclip button, drag-and-drop onto the box, and Ctrl+V paste of a screenshot. Each file becomes a chip: a thumbnail for images, a type icon plus name for others. Each chip has an ✕ to remove it before sending.
3. **Types:**
   - Images (PNG, JPG, WebP, GIF), PDF and any text file are kept as they are.
   - Office files are converted at upload, and the original is kept next to the conversion:
     - `.docx` → Markdown (headings, lists, tables);
     - `.xlsx` → one CSV per sheet;
     - `.pptx` → Markdown, one section per slide, with the slide text and speaker notes (slide images skipped).
   - Scanned PDFs: no text recognition; agents look at the pages directly.
4. **Limits:** 20 MB per file, 10 files per message. A clear inline error when a file is too large or of a type Sutra can't read.
5. **Drawing editor:**
   - Only for PNG, JPG and WebP, and only before sending.
   - Clicking an image chip opens it large in a dialog.
   - Tools:
     - Pen, Box, Arrow, Text;
     - colours red (default), yellow, blue, black;
     - Undo, Redo, Clear, Done, Cancel.
   - Done keeps both the original and `<name>.annotated.png`. The chip then shows the annotated image with a small pencil badge.
   - Once a message is sent, its images can't be edited. A sent image opens in the default app only.
6. **Afterwards:** the files show as chips wherever the message shows:
   - Activity;
   - the intake view;
   - follow-up threads;
   - Timeline and replay.

   Clicking a chip opens the file in the default app, using the existing "Open in default app" route.
7. **Design approval:** each unit shows a short "Uses: mockup.png, brief.docx" line with the attachments S3 assigned to it. This is display only: the user reassigns through the Edit notes.

Out of scope: agents sending images back; editing images that have already been sent; crop, blur or ellipse tools.

## How it works

### Upload and storage (Engine)

- `POST /api/uploads` (multipart, one file per request): validates the type and size and stages the file under `~/.sutra/uploads/<upload_id>/`. Office files are converted here.
  - Returns `{upload_id, name, kind: image|pdf|text|office, size, converted: [names]}`.
  - An annotated image is uploaded the same way with `annotates=<upload_id>` and is stored as `<stem>.annotated.png`.
- Every send endpoint (create project, intake answer/notes, follow-up, approval answer) accepts `attachments: [upload_id, ...]`, with at most 10. On send, the Engine:
  - copies the files into `<workspace>/inputs/<YYYY-MM-DD-HHMMSS>/`, conversions included;
  - records them on one event, `AttachmentsAdded {message_ref, files: [{path, name, kind, converted: [paths], annotated_of: path|null}]}`, so replay and history show them;
  - removes the staged copy.
- Projects are created before their workspace exists, so the create-project path must copy the files after the workspace is made.
- Sandbox: `inputs/` is readable by every unit and writable by none.
- Files are served for thumbnails through a read-only route, or the existing file route if one fits. The "open in default app" button works for `inputs/` paths.
- Conversion: use a small, maintained library per format (for example `python-docx`/`mammoth` for Word, `openpyxl` for Excel, `python-pptx` for PowerPoint). If a conversion fails, the original is still attached and the problem is shown as a note, not an error.

### Agents (VSM)

- **The role that receives the message reads the files:**
  - S5 at intake (questions, identity);
  - S5 for follow-ups (classify, answer);
  - the human-note turns (guidance, approval answers).

  The turn prompt lists each file's path and tells the role to open what it needs. For an annotated image, the prompt says: look at the annotated one first, and at the original if the markings hide something.
- **S3 assigns files to children:**
  - The child proposal in `first_structure` / `write_structure` / `judge_split` counters / `route_change` gets an `inputs: [path]` field.
  - The child's contract and its leaf `start` / `change_request` turns name those files.
  - `DesignProposed` carries the per-unit list for the approval's "Uses:" line.
- **Safety net:** every agent's situation includes one short line listing all project attachments (paths plus the message each came with), so a file S3 forgot to assign is still found.

### UI

- One shared `Attachments` component (button, drop zone, paste handler, chips, errors, upload progress) is used in all four places.
- An annotate dialog sits on a canvas over the image. It exports a PNG at the image's original resolution and uploads it with `annotates`.
- Chips for sent attachments appear in Activity, the intake view, follow-ups and the Timeline/replay (from `AttachmentsAdded`), and show "Uses:" on the design approval.

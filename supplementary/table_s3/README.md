# Table S3: language-model prompts of HSQC-Atlas version 1

This folder holds the exact prompts that the HSQC-Atlas pipeline sent to language models. Table S3 of the Supplementary Information cites it.

## Files

| File | Content |
|---|---|
| `Table_S3_compact.csv`, `Table_S3_compact.md` | Table S3 as printed in the Supplementary Information: 51 prompt roles, six columns. |
| `Table_S3_full.csv`, `Table_S3_full.md` | The same 51 rows with more columns: what the model received and had to return, what the output decided, the text status and the number of versions. |
| `Table_S3_versions.csv` | One line per version of a prompt that changed during production: hash, period of use, model, and whether it produced released values. |
| `prompts/` | 117 text files: 95 with final texts and 22 with earlier versions. |
| `Table_S3_prompts_verbatim.md` | All prompt texts in one file, for reading. |
| `SHA256SUMS` | SHA-256 of each file in this folder. |

## How to check the files

```
sha256sum -c SHA256SUMS
```

Each row of Table S3 gives the first 16 hexadecimal characters of the SHA-256 of its prompt files. They equal the start of the values in `SHA256SUMS`.

## How to read a prompt file

- A file is the text as the pipeline sent it. Each text was cut by a script from the file, the code or the call log that the production call read. No text was retyped. 2 earlier versions were rebuilt from their stored parts, and "Text status" marks them.
- A role with more than one text usually has one file per text, for example `.system` and `.user`. The "Prompt file" cell of Table S3 names each file of a role. `_vNN` marks an earlier version. Where one file holds several prompts of a role, or one of several texts that differ in one field, "Text status" says so.
- Where a script built the message, the file holds the lines of that script as written. The names in braces and the names joined with `+` are run-time fields.
- Where the script put a fixed text into the message by name, that text has its own file (`.user_head`, `.user_reword`). "Text status" in the full table says where it goes.
- A file marked "template" in Table S3 has run-time fields, such as the list of input files of one batch. The table gives the number of fields.
- Internal file paths, folder names, e-mail addresses, the client call of the model-serving endpoint and the interpreter path are replaced by the placeholders `<PROJECT_ROOT>`, `<HARVESTER_ROOT>`, `<EXTRACTION_ROOT>`, `<LICENCE_ROOT>`, `<IMAGE_ROUTE_ROOT>`, `<TMP>`, `<EMAIL>`, `<USER_AGENT>`, `<ENDPOINT_CLIENT>` and `<PYTHON>`. One internal run label was renamed (`Production run`, decision code `D-prod-2`). Nothing else was changed. Each `*_ROOT` placeholder stands for one internal project folder. A relative path is part of the text as sent.
- Each other mark in angle brackets, such as `<PMCID>` or `<doc_id>`, is part of the prompt as sent.
- A code such as `D1`, `D3` or `Q45` in a prompt is the internal label of a project decision. It is part of the text as sent.
- The hashes in the tables and in `SHA256SUMS` are those of the files in this folder. Where a placeholder replaced an internal value, the file differs from the text as sent in those places only.
- "Text status" in the full table says whether a text is verbatim from one source or was rebuilt from parts.

## What is not here

- Prompts of trial runs whose output was used for no decision about the pipeline or the database.
- The text that the Claude Code client adds to a call by itself: its default system prompt, where the brief does not replace it (path 2, and the roles that ran as subagents of a session), and the descriptions of its tools, where a call had tools. It is not a text of this project. No log of these runs holds it, so this entry rests on how the client works.
- 2 earlier versions that could not be recovered. `Table_S3_versions.csv` names them.
- Each text that was sent and is not in this folder, with the reason:
  - S3-08: Brief of the first start of text-route batch 02. Not recoverable: the run kept only the brief of its last start and logged no hash to check a candidate against.
  - S3-43: Lessons-reviewer brief of the batch 01 and batch 02 calls. Not recoverable: the stored brief is dated after both calls, and the text that they used was not found.
  - S3-08: Brief of a failed text-route batch 03 run. Recovered, but the run failed: its 590 read attempts are not production reads.
  - S3-30: Earlier wording of the image-route reader task, batches 000 to 015. Not kept; those batches were a proof of concept and are not in version 1.
  - S3-46: Earlier wording of the text-route ground-truth brief, sent in one smoke-test call. Test call only: its output was not used, and that batch ran again with the final brief.
- The model version behind a serving endpoint, and a reasoning setting or a client version that no log holds. Table S3 marks these "not recorded".

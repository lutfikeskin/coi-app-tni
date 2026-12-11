# Extraction review

After an uploaded policy PDF is extracted, a user reviews the proposed policy next to the document: they correct fields, coverages and vehicles, and choose `Save to the Database`, which writes the policy record. Uploading needs the extraction provider. Reviewing an extraction that has already finished does not.

## Sub-features

- `review-open` opens a finished extraction's review with the PDF viewer and editable fields.
- `review-save` saves the reviewed policy to the database.
- `upload` uploads a PDF and runs extraction. It is unreachable without a provider key and the maintainer's go-ahead.

## How to get to it (user POV)

- Sidebar or dashboard: `Process new policy` or `+ Process policies`. The document queue there lists finished jobs and opens their review.
- A review link: `<base>/policies/process/jobs/<job uuid>/review`.

## Driving it with coi_verify.py

Preconditions:

- `doctor` prints `READY`.
- The seeded succeeded job exists. Its id is in `state.json` as `review_job_uuid`. It proposes `E2E-SAVE-1` for `Ada Lovelace`, from a blank 2-page PDF.

Run `coi_verify.py drive review`. It does the following:

- **Open.** Goes to the review link. `#review-pdf-viewer` is visible, `input[name="insured_name"]` holds `Ada Lovelace`, and a `Save to the Database` button is shown.
- **Save.** Clicks `Save to the Database`. The save answers with a redirect to `<base>/policies/process?saved=1&policy_id=<new id>`.
- **Read back.** `db.json` shows the policy `E2E-SAVE-1` stored.

## Gotchas

- Never upload on this instance to "test extraction". Without a key the job fails, and with one it calls Gemini. Upload stays unverified unless the maintainer approves a provider run.
- The review shows a `Related policies` card, because `E2E-COI-1` has the same insured. Saving goes ahead without a decision on it.
- Save works only once per job, so `launch` again to repeat it.
- If the page instead shows `source extraction run tenant does not match the policy term`, the seeded job points at an extraction run that was never committed. The seed's fake extractor must commit its run, as the real pipeline does.
- Autosave stores a draft as fields change. `Discard draft` returns to the extracted values.

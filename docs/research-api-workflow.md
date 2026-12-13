# Non-fiction research API workflow (P4)

P4 supports non-fiction source research and evidence-linked drafts through the API. The web and mobile screens are scheduled for P11–P13. Use `http://localhost:8000/docs` or follow this workflow.

## 1. Create a project and collect sources

Register or sign in, then create a `nonfiction` project. Every route uses `/api/v1/workspaces/{workspace_id}/projects/{project_id}/research` and a bearer token.

Add a source manually with `POST .../sources`:

```json
{
  "url":"https://example.org/urban-canopy-study",
  "title":"Urban Canopy Study",
  "authors":["A. Researcher"],
  "publisher":"City Research Institute",
  "source_type":"journal",
  "locator":"Results, table 2",
  "excerpt":"Paste a short passage you have permission to use.",
  "notes":"Check the study sample before citing."
}
```

Or request a web research run using `POST .../runs` with `{"query":"What evidence links tree canopy and neighborhood heat?"}`. The run stores its report and URL citations and creates project source records for cited URLs. Save the returned source IDs. See `GET .../sources` and `GET .../runs` to retrieve project records. Archived sources remain visible; reactivate one with `PATCH .../sources/{source_id}` and `{"status":"active"}` before using it in a new draft.

## 2. Generate a source-grounded draft

Call `POST .../drafts`:

```json
{
  "title":"Heat and Tree Canopy",
  "brief":"Explain how tree canopy relates to neighborhood heat exposure.",
  "source_ids":["<source UUID>","<another source UUID>"],
  "research_run_id":"<optional research run UUID>",
  "target_word_count":1200
}
```

Use active source IDs from this same project. A research run is optional. Every generated paragraph must cite at least one selected source, and the API rejects a model response that cites an unselected ID rather than storing it. The response contains the draft, each paragraph’s source IDs, a body checksum, version, and provider metadata.

## 3. Edit, compare, and review

Create an immutable user-edited version with `POST .../drafts/{draft_id}/revisions`:

```json
{
  "paragraphs":[
    {"text":"Equitably distributed tree canopy can lower heat exposure.","source_ids":["<source UUID>"]}
  ]
}
```

Each paragraph needs at least one active source ID in the same project. Versions can be created from generated, approved, or rejected drafts; the original is preserved. Compare the new version with its predecessor at `GET .../drafts/{draft_id}/diff`; use `?against_version=1` for a chosen baseline. `GET .../drafts?series_id={series_id}` lists the series history.

Approve or reject a version once with `POST .../drafts/{draft_id}/review` and `{"decision":"approved","comment":"Evidence checked"}`. Rejection does not write to the manuscript. Approval writes canonical paragraph nodes and one citation node per paragraph source. A later approved version updates matching nodes and archives removed paragraphs or citations. Locks on the chapter, paragraph, or citation prevent replacement.

## Common responses

- `401`: missing, expired, or revoked bearer token.
- `403`: read access without workspace editor permissions.
- `404`: source, research run, draft, series, or project is not available in this project.
- `409`: duplicate source URL, a draft that already has a review decision, or locked manuscript content.
- `422`: invalid fields, duplicate IDs, inactive sources, or source IDs outside this project.
- `502`: provider failure or a model citation outside the selected source set.
- `503`: missing `OPENAI_API_KEY`.

Live research and writing require API access and available credits. Automated tests use mocked provider responses. The API key stays on the backend; do not put it in a browser or mobile app.

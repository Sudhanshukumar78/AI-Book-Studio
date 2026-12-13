# Fiction API workflow (P3)

P3 currently exposes fiction writing through the API. The web and mobile screens are scheduled for P11–P13. Use the API docs at `http://localhost:8000/docs` or follow this order when calling the endpoints directly.

## 1. Sign in and create a fiction project

Register at `POST /api/v1/auth/register` (or sign in at `/api/v1/auth/login`). Keep the returned `access_token` private and send it as `Authorization: Bearer <token>`. The registration response contains `default_workspace_id`.

Create a project at `POST /api/v1/workspaces/{workspace_id}/projects`:

```json
{"name":"The River Archive","genre":"fiction","language":"en"}
```

Save the returned project `id`; fiction routes require both the workspace ID and project ID. A non-fiction project returns `409` from the fiction studio, and users outside the workspace receive `404`.

## 2. Generate and review an outline

Call `POST /api/v1/workspaces/{workspace_id}/projects/{project_id}/fiction/outlines` with:

```json
{
  "brief":"A cartographer finds letters that predict a dangerous flood.",
  "tone":"Atmospheric and restrained",
  "audience":"Adult literary mystery readers",
  "target_chapter_count":3,
  "target_words_per_chapter":250
}
```

Briefs must be 20–12,000 characters; chapter count must be 3–20; target length must be 250–5,000 words. The response includes ordered chapters and their IDs. Check and revise the outline before approval. Create a user-edited outline version at `POST .../outlines/{outline_id}/revisions` using `title`, `premise`, and the complete `chapters` array. Each revision gets a new outline ID and version.

Approve or reject an outline at `POST .../outlines/{outline_id}/review`:

```json
{"decision":"approved","comment":"Outline accepted"}
```

An outline can be reviewed once. Approval creates canonical chapter nodes in the manuscript. Chapter drafting before approval returns `409`.

## 3. Draft, revise, compare, and review a chapter

Generate a draft at `POST .../chapters/{chapter_id}/drafts`:

```json
{"direction":"Keep the prose restrained.","include_previous_chapters":true}
```

When earlier chapters have approved prose, the latest three are supplied as continuity context. A model-generated draft is a proposal; it does not change the canonical manuscript until approval.

Edit the prose directly as a new immutable version at `PUT .../chapters/{chapter_id}/drafts/{draft_id}/revision`:

```json
{"paragraphs":["Mira followed the new letter into the rain."]}
```

Empty paragraphs are removed; at least one non-empty paragraph is required. A draft is limited to 50 paragraphs and 75,000 characters. Compare it with the previous version at `GET .../chapters/{chapter_id}/drafts/{draft_id}/diff`. Use `?against_version=1` to compare against a specific version.

Approve or reject each draft once at `POST .../chapters/{chapter_id}/drafts/{draft_id}/review`. If a draft is rejected, create a new edited or generated version; the same draft cannot be reviewed again. Approval writes prose paragraphs as individually revisioned canonical manuscript nodes. Replacing a longer approved draft archives the surplus paragraph nodes; locked chapters or active paragraphs cannot be overwritten.

## Common responses

- `401`: missing, expired, or revoked session token.
- `403`: the user can read the project but does not have an editor role.
- `404`: project, outline, chapter, or draft is absent or outside the requested project.
- `409`: required workflow step is missing, content is locked, or the item has already been reviewed.
- `422`: request fields exceed the documented validation limits.
- `502`: the model provider failed or returned a result outside the requested schema.
- `503`: `OPENAI_API_KEY` is not configured.

For local setup and the full route prefix, see the [repository README](../README.md). Provider calls in automated tests are mocked; a real generation request uses the configured OpenAI API key and may incur API usage charges.

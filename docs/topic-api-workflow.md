# Topic planning API workflow (P5)

P5 provides a versioned topic, subtopic, and headline outline through the API. The interactive web and mobile studio is scheduled for P11–P13. Open `http://localhost:8000/docs` to try the routes. Every request uses a bearer token and the project path below:

```text
/api/v1/workspaces/{workspace_id}/projects/{project_id}/topics
```

## 1. Generate a plan

Create a `nonfiction` or `fiction` project, then call `POST .../plans`:

```powershell
$base = "http://localhost:8000/api/v1/workspaces/$workspaceId/projects/$projectId/topics"
$headers = @{ Authorization = "Bearer $accessToken" }
$plan = Invoke-RestMethod -Method Post -Uri "$base/plans" -Headers $headers -ContentType "application/json" -Body (@{
    brief = "Explain how urban form changes daily life and access."
    target_topics = 5
    target_subtopics = 3
    target_headlines = 4
} | ConvertTo-Json)
```

The response starts at `version: 1` and includes the plan ID and the complete tree. Save the plan ID and current version. Generated counts must match the requested counts; if the model does not follow them, the API returns HTTP 502 and does not create a plan.

## 2. Read, edit, and lock nodes

Use `GET .../plans` to list plans, `GET .../plans/{plan_id}` for the current version, or `GET .../plans/{plan_id}/versions/{version}` for an immutable older version.

Edit the complete tree with `PUT .../plans/{plan_id}`. Include the version you last read:

```powershell
$plan.topics[0].title = "Urban form and everyday opportunity"
$plan = Invoke-RestMethod -Method Put -Uri "$base/plans/$($plan.id)" -Headers $headers -ContentType "application/json" -Body (@{
    expected_version = $plan.version
    title = $plan.title
    brief = $plan.brief
    topics = $plan.topics
} | ConvertTo-Json -Depth 30)
```

Topics need at least two subtopics; each subtopic needs at least two headlines; headlines cannot have children. IDs must be unique in the plan, and a plan cannot exceed 500 nodes. New node IDs are assigned by the server. Lock or unlock a node with `POST .../plans/{plan_id}/nodes/{node_id}/lock` and body `{"expected_version":2,"locked":true}`. Locked branches cannot be edited, moved, deleted, or replaced until unlocked.

## 3. Regenerate only the selected scope

Call `POST .../plans/{plan_id}/nodes/{node_id}/regenerate` with the current version:

```json
{
  "expected_version": 2,
  "scope": "subtree",
  "direction": "Focus on practical access to work and services.",
  "target_subtopics": 3,
  "target_headlines": 4
}
```

Use `scope: "node"` to revise a node title and summary while retaining its children. Use `scope: "subtree"` to replace that node’s descendants. Unaffected siblings retain their IDs and content. The API rejects changes that touch locked nodes and discards generated output if the plan changes while the provider call is running.

## 4. Compare and review

`GET .../plans/{plan_id}/versions` lists history. Compare versions with `GET .../plans/{plan_id}/diff?from_version=1&to_version=3`. Approve or reject the version you last read with `POST .../plans/{plan_id}/review` and `{"expected_version":3,"decision":"approved","comment":"Outline reviewed"}`. Each version can receive one review decision; make a new version before reviewing further changes.

## Common responses

- `401`: missing, expired, or revoked bearer token.
- `403`: a viewer tried to generate, edit, lock, regenerate, or review.
- `404`: project, plan, version, or node is not available in this project.
- `409`: stale `expected_version`, an already-reviewed version, or a locked branch. Reload the current plan and retry after resolving any locks.
- `422`: invalid tree hierarchy, duplicate IDs, missing version, or out-of-range counts.
- `502`: provider failure or an outline that does not meet the requested counts.
- `503`: `OPENAI_API_KEY` is missing.

Automated tests mock the provider. Live generation needs a configured key and available OpenAI credits. Keep the key on the API server; do not send it from a browser or mobile client.
